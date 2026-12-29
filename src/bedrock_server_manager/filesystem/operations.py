"""Validated archive extraction and rollback for content replacement."""

import asyncio
import errno
import logging
import os
import shutil
import stat
import tempfile
import threading
import time
import zipfile
from collections.abc import AsyncIterator, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import asynccontextmanager, suppress
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable
from zipfile import BadZipFile, ZipFile, ZipInfo

from ..error import FileOperationError, UserInputError
from ..foundation.concurrency import check_cancellation, copy_stream, run_in_thread
from ..foundation.io import resolve_io_workers, run_concurrent_tasks

logger = logging.getLogger(__name__)

MAX_ARCHIVE_ENTRIES = 50_000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB
DEFAULT_CONTENT_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB
DEFAULT_PLUGIN_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB
DEFAULT_THEME_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MiB
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


class FileSizeLimitError(FileOperationError):
    """Raised when a streamed upload exceeds its configured byte limit."""


def _fsync_dir(directory: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


async def _await_shielded(coro) -> None:
    task = asyncio.ensure_future(coro)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    try:
        task.result()
    finally:
        if cancelled:
            raise asyncio.CancelledError


def resolve_contained_path(
    base: str | Path,
    child: str,
    *,
    single_segment: bool = False,
    reject_symlink: bool = False,
) -> Path:
    """Resolve ``child`` under ``base`` and reject path traversal escapes."""
    if not isinstance(child, str) or not child or not child.strip():
        raise UserInputError("Path component cannot be empty.")
    if any(ord(c) < 32 or ord(c) == 127 for c in child):
        raise UserInputError("Path contains invalid control characters.")
    if Path(child).is_absolute():
        raise UserInputError(f"Absolute path is not allowed: {child!r}")
    if single_segment and ("/" in child or "\\" in child or child in (".", "..")):
        raise UserInputError(f"Invalid path name: {child!r}")
    base_resolved = Path(base).resolve()
    candidate = base_resolved / child
    if reject_symlink:
        probe = base_resolved
        for part in Path(child).parts:
            probe = probe / part
            if probe.is_symlink():
                raise UserInputError(f"Symlink paths are not allowed: {child!r}")
    resolved = candidate.resolve()
    if resolved == base_resolved or not resolved.is_relative_to(base_resolved):
        raise UserInputError(f"Path escapes allowed directory: {child!r}")
    return resolved


def atomic_stream_file(
    source: BinaryIO,
    target: Path,
    cancellation_event: threading.Event | None = None,
    validate: Callable[[Path], None] | None = None,
    max_bytes: int | None = None,
    *,
    overwrite: bool = True,
) -> int:
    """Finish a streamed upload before publishing it at ``target``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise UserInputError(f"Symlink targets are not allowed: {target.name!r}")
    if not overwrite and target.exists():
        raise FileExistsError(f"Destination file already exists: {target.name!r}")
    descriptor, name = tempfile.mkstemp(prefix="bsm-upload-", dir=target.parent)
    temporary = Path(name)
    total_written = 0
    try:
        with os.fdopen(descriptor, "wb") as output:
            while chunk := source.read(1024 * 1024):
                if cancellation_event is not None and cancellation_event.is_set():
                    raise InterruptedError("Upload was cancelled.")
                total_written += len(chunk)
                if max_bytes is not None and total_written > max_bytes:
                    raise FileSizeLimitError(
                        f"Upload exceeds maximum allowed size of {max_bytes} bytes."
                    )
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if cancellation_event is not None and cancellation_event.is_set():
            raise InterruptedError("Upload was cancelled.")
        if validate is not None:
            validate(temporary)
        if target.is_symlink():
            raise UserInputError(f"Symlink targets are not allowed: {target.name!r}")
        if overwrite:
            os.replace(temporary, target)
        else:
            try:
                os.link(temporary, target)
            except FileExistsError:
                raise
            except OSError as exc:
                if exc.errno not in {
                    errno.EXDEV,
                    errno.EPERM,
                    errno.ENOTSUP,
                    getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
                    errno.ENOSYS,
                }:
                    raise
                if target.exists() or target.is_symlink():
                    raise FileExistsError(
                        f"Destination file already exists: {target.name!r}"
                    ) from exc
                os.replace(temporary, target)
        _fsync_dir(target.parent)
        return total_written
    finally:
        temporary.unlink(missing_ok=True)


def validate_archive(
    archive: ZipFile,
    *,
    max_entries: int = MAX_ARCHIVE_ENTRIES,
    max_total_bytes: int = MAX_ARCHIVE_UNCOMPRESSED_BYTES,
) -> None:
    """Reject unsafe names, links, zip bombs, and conflicting entries before writing files."""
    members = archive.infolist()
    if len(members) > max_entries:
        raise BadZipFile(
            f"Archive contains {len(members)} entries (limit: {max_entries})."
        )
    entries: dict[str, bool] = {}
    total_uncompressed = 0
    for member in members:
        name = member.filename.replace("\\", "/")
        path = PurePosixPath(name)
        if (
            not name
            or path.is_absolute()
            or ".." in path.parts
            or any(":" in part for part in path.parts)
            or any(
                part.rstrip(" .").split(".", 1)[0].casefold() in _WINDOWS_RESERVED_NAMES
                for part in path.parts
            )
            or stat.S_ISLNK(member.external_attr >> 16)
        ):
            raise BadZipFile(f"Unsafe archive entry: {member.filename!r}")
        total_uncompressed += max(0, member.file_size)
        if total_uncompressed > max_total_bytes:
            raise BadZipFile(
                f"Archive uncompressed size exceeds limit ({max_total_bytes} bytes)."
            )
        key = str(path).casefold()
        if key in entries:
            raise BadZipFile(f"Duplicate archive entry: {member.filename!r}")
        entries[key] = member.is_dir()
    for name in entries:
        for parent in PurePosixPath(name).parents:
            parent_key = str(parent).casefold()
            if parent_key in entries and not entries[parent_key]:
                raise BadZipFile(f"Conflicting archive entry: {name!r}")


def extract_archive(
    archive: ZipFile,
    target: str | Path,
    members: Iterable[ZipInfo] | None = None,
    cancellation_event: threading.Event | None = None,
    *,
    max_total_bytes: int = MAX_ARCHIVE_UNCOMPRESSED_BYTES,
    max_workers: int | None = None,
) -> None:
    validate_archive(archive, max_total_bytes=max_total_bytes)
    target_resolved = Path(target).resolve()
    member_list = list(archive.infolist() if members is None else members)
    file_tasks: list[tuple[ZipInfo, Path]] = []
    created_dirs: set[Path] = set()

    for member in member_list:
        check_cancellation(cancellation_event)
        # Normalize Windows separators consistently with validation.
        normalized = member.filename.replace("\\", "/")
        destination = target_resolved.joinpath(*PurePosixPath(normalized).parts)
        if not destination.resolve().is_relative_to(target_resolved):
            raise BadZipFile(f"Archive entry escapes target: {member.filename!r}")
        if member.is_dir():
            if destination not in created_dirs:
                destination.mkdir(parents=True, exist_ok=True)
                created_dirs.add(destination)
        else:
            parent = destination.parent
            if parent not in created_dirs:
                parent.mkdir(parents=True, exist_ok=True)
                created_dirs.add(parent)
            file_tasks.append((member, destination))

    if not file_tasks:
        return

    workers = resolve_io_workers(max_workers)
    archive_path = (
        archive.filename
        if isinstance(archive.filename, (str, os.PathLike))
        and os.path.isfile(archive.filename)
        else None
    )
    total_written = 0
    bytes_lock = threading.Lock()

    def _track_written(chunk: bytes) -> None:
        nonlocal total_written
        with bytes_lock:
            total_written += len(chunk)
            if total_written > max_total_bytes:
                raise BadZipFile(
                    f"Archive extracted size exceeds limit ({max_total_bytes} bytes)."
                )

    if workers <= 1 or len(file_tasks) <= 1 or archive_path is None:
        for member, destination in file_tasks:
            check_cancellation(cancellation_event)
            with archive.open(member) as source, destination.open("wb") as output:
                copy_stream(source, output, cancellation_event, on_chunk=_track_written)
        return

    local = threading.local()
    opened_handles: list[ZipFile] = []
    handles_lock = threading.Lock()

    def _thread_zip() -> ZipFile:
        zf: ZipFile | None = getattr(local, "zf", None)
        if zf is None:
            zf = ZipFile(archive_path, "r")
            local.zf = zf
            with handles_lock:
                opened_handles.append(zf)
        return zf

    def _extract_one(task: tuple[ZipInfo, Path], abort_event: threading.Event) -> None:
        member, destination = task
        check_cancellation(cancellation_event)
        if abort_event.is_set():
            raise InterruptedError("Archive extraction aborted.")
        zf = _thread_zip()

        def _on_chunk(chunk: bytes) -> None:
            if abort_event.is_set():
                raise InterruptedError("Archive extraction aborted.")
            _track_written(chunk)

        with zf.open(member) as source, destination.open("wb") as output:
            copy_stream(source, output, cancellation_event, on_chunk=_on_chunk)

    try:
        run_concurrent_tasks(
            file_tasks,
            _extract_one,
            max_workers=workers,
            cancellation_event=cancellation_event,
            thread_name_prefix="bsm-zip-extract",
        )
    finally:
        for handle in opened_handles:
            with suppress(Exception):
                handle.close()


class FileTransaction:
    """Keep previous content until every replacement has succeeded."""

    def __init__(self, journal: Path):
        self.journal = journal
        self.saved: list[tuple[Path, Path | None]] = []
        self.created_dirs: list[Path] = []

    def mkdir(self, directory: Path) -> None:
        if not directory.exists():
            self.mkdir(directory.parent)
            directory.mkdir()
            self.created_dirs.append(directory)

    def watch(self, target: Path) -> None:
        if any(path == target for path, _ in self.saved):
            return
        present = target.exists() or target.is_symlink()
        backup = self.journal / str(len(self.saved)) if present else None
        if backup is not None:
            if target.is_symlink():
                os.symlink(os.readlink(target), backup)
            elif target.is_dir():
                shutil.copytree(target, backup, symlinks=True)
            else:
                shutil.copy2(target, backup)
        self.saved.append((target, backup))

    def retire(self, target: Path) -> None:
        if not (target.exists() or target.is_symlink()):
            return
        backup = self.journal / str(len(self.saved))
        os.replace(target, backup)
        self.saved.append((target, backup))

    def replace(self, source: Path, target: Path) -> None:
        self.mkdir(target.parent)
        if target.exists() or target.is_symlink():
            self.retire(target)
        else:
            self.saved.append((target, None))
        os.replace(source, target)

    def rollback(self) -> None:
        errors: list[Exception] = []
        for target, backup in reversed(self.saved):
            try:
                if not target.is_symlink() and target.is_dir():
                    shutil.rmtree(target)
                elif target.exists() or target.is_symlink():
                    target.unlink()
                if backup is not None:
                    os.replace(backup, target)
            except Exception as error:
                errors.append(error)
        for directory in reversed(self.created_dirs):
            with suppress(OSError):
                directory.rmdir()
        if errors:
            if len(errors) == 1:
                raise errors[0]
            raise ExceptionGroup("FileTransaction rollback failed", errors)


@asynccontextmanager
async def file_transaction(parent: str | Path) -> AsyncIterator[FileTransaction]:
    journal: Path | None = None

    def create() -> None:
        nonlocal journal
        journal = Path(tempfile.mkdtemp(prefix="bsm-rollback-", dir=parent))

    try:
        await run_in_thread(create)
    except BaseException:
        if journal is not None:
            with suppress(BaseException):
                await _await_shielded(run_in_thread(shutil.rmtree, journal))
        raise
    assert journal is not None
    transaction = FileTransaction(journal)
    try:
        yield transaction
    except BaseException as original:
        try:
            await _await_shielded(run_in_thread(transaction.rollback))
        except BaseException as rollback_error:
            original.add_note(
                f"Rollback also failed ({type(rollback_error).__name__}); recovery journal: {journal}"
            )
            logger.exception(
                "Rollback failed; previous content retained at %s", journal
            )
            raise original
        try:
            await _await_shielded(run_in_thread(shutil.rmtree, journal))
        except BaseException as cleanup_error:
            original.add_note(
                f"Rollback cleanup also failed: {type(cleanup_error).__name__}"
            )
        raise
    else:
        await _await_shielded(run_in_thread(shutil.rmtree, journal))


_ZIP_SMALL_FILE_LIMIT = 4 * 1024 * 1024


def atomic_world_archive(
    source: str,
    target: str,
    cancellation_event: threading.Event | None = None,
    *,
    max_workers: int | None = None,
) -> None:

    source_root = Path(source)
    destination = Path(target)
    workers = resolve_io_workers(max_workers)
    directories: list[str] = []
    small_files: list[tuple[Path, str, os.stat_result]] = []
    large_files: list[tuple[Path, str]] = []

    def _walk(current: Path, rel_prefix: str) -> None:
        check_cancellation(cancellation_event)
        with os.scandir(current) as it:
            entries = sorted(it, key=lambda item: item.name)
        for entry in entries:
            check_cancellation(cancellation_event)
            rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            child = current / entry.name
            if entry.is_dir(follow_symlinks=False):
                directories.append(rel + "/")
                _walk(child, rel)
            elif entry.is_file(follow_symlinks=False):
                st = entry.stat(follow_symlinks=False)
                if workers > 1 and st.st_size <= _ZIP_SMALL_FILE_LIMIT:
                    small_files.append((child, rel, st))
                else:
                    large_files.append((child, rel))

    _walk(source_root, "")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="bsm-export-", dir=destination.parent
    ) as staging:
        archive_path = Path(staging) / "world.zip"
        with zipfile.ZipFile(
            archive_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for directory in directories:
                check_cancellation(cancellation_event)
                archive.writestr(ZipInfo(directory), b"")

            if workers > 1 and len(small_files) > 1:
                abort_event = threading.Event()
                effective_workers = min(workers, len(small_files))
                max_in_flight = effective_workers * 4

                def _read_small(
                    item: tuple[Path, str, os.stat_result],
                ) -> tuple[str, bytes, os.stat_result]:
                    path, rel, st = item
                    check_cancellation(cancellation_event)
                    if abort_event.is_set():
                        raise InterruptedError("World export aborted.")
                    return rel, path.read_bytes(), st

                with ThreadPoolExecutor(
                    max_workers=effective_workers,
                    thread_name_prefix="bsm-world-zip",
                ) as executor:
                    in_flight: set[Future[tuple[str, bytes, os.stat_result]]] = set()
                    it = iter(small_files)
                    try:
                        while True:
                            check_cancellation(cancellation_event)
                            while len(in_flight) < max_in_flight:
                                try:
                                    item = next(it)
                                except StopIteration:
                                    break
                                in_flight.add(executor.submit(_read_small, item))
                            if not in_flight:
                                break
                            done, in_flight = wait(
                                in_flight, return_when=FIRST_COMPLETED
                            )
                            for future in done:
                                rel, data, st = future.result()
                                dt = time.localtime(st.st_mtime)[:6]
                                if dt[0] < 1980:
                                    dt = (1980, 1, 1, 0, 0, 0)
                                info = ZipInfo(rel, date_time=dt)
                                info.compress_type = zipfile.ZIP_DEFLATED
                                info.external_attr = (st.st_mode & 0xFFFF) << 16
                                archive.writestr(info, data)
                    except BaseException:
                        abort_event.set()
                        for future in in_flight:
                            future.cancel()
                        raise
            else:
                for path, rel, _ in small_files:
                    check_cancellation(cancellation_event)
                    archive.write(path, arcname=rel)

            for path, rel in large_files:
                check_cancellation(cancellation_event)
                archive.write(path, arcname=rel)

        with archive_path.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(archive_path, destination)
        _fsync_dir(destination.parent)


atomic_directory_archive = atomic_world_archive
