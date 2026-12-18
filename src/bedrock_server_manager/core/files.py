"""Validated archive extraction and rollback for content replacement."""

import logging
import os
import shutil
import stat
import tempfile
import threading
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager, suppress
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable
from zipfile import BadZipFile, ZipFile, ZipInfo

from ..error import FileOperationError, UserInputError
from ..utils.threads import check_cancellation, copy_stream, run_in_thread

logger = logging.getLogger(__name__)

MAX_ARCHIVE_ENTRIES = 50_000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB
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
    if single_segment and ("/" in child or "\\" in child or child in (".", "..")):
        raise UserInputError(f"Invalid path name: {child!r}")
    base_resolved = Path(base).resolve()
    candidate = base_resolved / child
    if reject_symlink and candidate.is_symlink():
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
) -> None:
    """Finish a streamed upload before replacing any existing destination."""
    target.parent.mkdir(parents=True, exist_ok=True)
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
        os.replace(temporary, target)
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
) -> None:
    validate_archive(archive, max_total_bytes=max_total_bytes)
    target_resolved = Path(target).resolve()
    total_written = 0

    def _track_written(chunk: bytes) -> None:
        nonlocal total_written
        total_written += len(chunk)
        if total_written > max_total_bytes:
            raise BadZipFile(
                f"Archive extracted size exceeds limit ({max_total_bytes} bytes)."
            )

    for member in archive.infolist() if members is None else members:
        check_cancellation(cancellation_event)
        # Normalize Windows separators consistently with validation.
        normalized = member.filename.replace("\\", "/")
        destination = target_resolved.joinpath(*PurePosixPath(normalized).parts)
        if not destination.resolve().is_relative_to(target_resolved):
            raise BadZipFile(f"Archive entry escapes target: {member.filename!r}")
        if member.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("wb") as output:
                copy_stream(source, output, cancellation_event, on_chunk=_track_written)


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
        backup = self.journal / str(len(self.saved)) if target.exists() else None
        if backup is not None:
            if target.is_dir():
                shutil.copytree(target, backup)
            else:
                shutil.copy2(target, backup)
        self.saved.append((target, backup))

    def retire(self, target: Path) -> None:
        if not target.exists():
            return
        backup = self.journal / str(len(self.saved))
        os.replace(target, backup)
        self.saved.append((target, backup))

    def replace(self, source: Path, target: Path) -> None:
        self.mkdir(target.parent)
        if target.exists():
            self.retire(target)
        else:
            self.saved.append((target, None))
        os.replace(source, target)

    def rollback(self) -> None:
        for target, backup in reversed(self.saved):
            if not target.is_symlink() and target.is_dir():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            if backup is not None:
                os.replace(backup, target)
        for directory in reversed(self.created_dirs):
            with suppress(OSError):
                directory.rmdir()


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
            await run_in_thread(shutil.rmtree, journal)
        raise
    assert journal is not None
    transaction = FileTransaction(journal)
    try:
        yield transaction
    except BaseException as original:
        try:
            await run_in_thread(transaction.rollback)
        except BaseException as rollback_error:
            original.add_note(
                f"Rollback also failed ({type(rollback_error).__name__}); recovery journal: {journal}"
            )
            logger.exception(
                "Rollback failed; previous content retained at %s", journal
            )
            raise original
        try:
            await run_in_thread(shutil.rmtree, journal)
        except BaseException as cleanup_error:
            original.add_note(
                f"Rollback cleanup also failed: {type(cleanup_error).__name__}"
            )
        raise
    else:
        await run_in_thread(shutil.rmtree, journal)


def atomic_world_archive(source: str, target: str) -> None:
    destination = Path(target)
    with tempfile.TemporaryDirectory(
        prefix="bsm-export-", dir=destination.parent
    ) as staging:
        archive = shutil.make_archive(
            base_name=str(Path(staging) / "world"),
            format="zip",
            root_dir=source,
            base_dir=".",
        )
        os.replace(archive, destination)
