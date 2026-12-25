"""Unified server snapshots with selective restore and persistent recovery."""

import asyncio
import hashlib
import json
import logging
import os
import platform
import shutil
import stat
import threading
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, BinaryIO, Callable, Literal
from uuid import uuid4

from pydantic import SecretStr

from ..config.const import get_installed_version
from ..credentials import (
    BackupCredentials,
    KeyRecord,
    key_id,
    private_directory,
    protect,
)
from ..error import BackupRestoreError, ConfigurationError
from ..events.operations import OperationName, report_operation_stage
from ..logging import log_operation_error
from ..models.common import CleanupResult
from ..utils.io import (
    DEFAULT_IO_WORKERS,
    MAX_IO_WORKERS,
    get_io_workers,
    resolve_io_workers,
    run_concurrent_tasks,
    temporary_directory,
)
from ..utils.progress import report_stage
from ..utils.threads import check_cancellation, run_in_thread
from .archive import (
    build_payload,
    check_manifest_limits,
    digest,
    header,
    publish_archive,
    safe_name,
    unpack,
    write_archive,
)
from .catalog import ManagedBackups, now
from .contents import SelectableComponent
from .models import (
    COMPONENTS,
    PACK_COMPONENTS,
    PREFIXES,
    BackupFile,
    BackupManifest,
    BackupMode,
    BackupSummary,
    Component,
    RestorePlan,
    RestoreRecoveryState,
    RestoreResult,
    ServerSettingsExport,
)
from .recovery import RestoreJournal, apply_settings, settings_export
from .selection import selection, server_entries
from .spool import CaptureSpool
from .work import FileWork, backup_worker, tree_paths

if TYPE_CHECKING:
    from ..core.bedrock_server import BedrockServer


DEFAULT_COPY_WORKERS = DEFAULT_IO_WORKERS
MAX_COPY_WORKERS = MAX_IO_WORKERS
SMALL_FILE_BUFFER_LIMIT = 4 * 1024 * 1024
resolve_copy_workers = resolve_io_workers


def is_link(source: Path) -> bool:
    return source.is_symlink() or bool(
        getattr(source.lstat(), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _norm_path_key(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def copy_source(
    source: Path,
    target: Path,
    cancellation_event: threading.Event | None = None,
    *,
    hashes: dict[Path, tuple[int, int, str]] | None = None,
    inherited_private: bool = False,
    spool: CaptureSpool | None = None,
    stage_callback=None,
    materialize: bool = True,
    max_workers: int | None = None,
    size_limits: dict[Path, int] | dict[str, int] | None = None,
) -> None:
    """Portable multi-threaded capture with optional spool-only mode and bounded memory."""
    if not materialize and spool is None:
        raise ValueError("Spool-only capture requires a CaptureSpool.")
    workers = resolve_copy_workers(max_workers)
    normalized_limits = (
        {_norm_path_key(key): value for key, value in size_limits.items()}
        if size_limits
        else None
    )
    work = FileWork("Copying backup files", stage_callback, workers=1)
    status = "failed"
    created_dirs: set[Path] = set()
    hashes_lock = threading.Lock()
    try:
        work.progress(force=True)
        file_tasks = _collect_copy_tasks(
            source,
            target,
            cancellation_event,
            spool=spool,
            work=work,
            created_dirs=created_dirs,
            materialize=materialize,
        )
        effective_workers = min(workers, len(file_tasks)) if len(file_tasks) > 1 else 1
        work.workers = effective_workers
        if effective_workers <= 1:
            for src_path, dst_path, src_stat in file_tasks:
                _copy_single_file(
                    src_path,
                    dst_path,
                    src_stat,
                    cancellation_event=cancellation_event,
                    abort_event=None,
                    hashes=hashes,
                    hashes_lock=hashes_lock,
                    inherited_private=inherited_private,
                    spool=spool,
                    work=work,
                    materialize=materialize,
                    size_limits=normalized_limits,
                )
        else:
            abort_event = threading.Event()
            max_in_flight = effective_workers * 8
            with ThreadPoolExecutor(
                max_workers=effective_workers,
                thread_name_prefix="bsm-backup-copy",
            ) as executor:
                in_flight: set[Future[None]] = set()
                task_iter = iter(file_tasks)
                try:
                    while True:
                        check_cancellation(cancellation_event)
                        while len(in_flight) < max_in_flight:
                            try:
                                src_path, dst_path, src_stat = next(task_iter)
                            except StopIteration:
                                break
                            in_flight.add(
                                executor.submit(
                                    _copy_single_file,
                                    src_path,
                                    dst_path,
                                    src_stat,
                                    cancellation_event=cancellation_event,
                                    abort_event=abort_event,
                                    hashes=hashes,
                                    hashes_lock=hashes_lock,
                                    inherited_private=inherited_private,
                                    spool=spool,
                                    work=work,
                                    materialize=materialize,
                                    size_limits=normalized_limits,
                                )
                            )
                        if not in_flight:
                            break
                        done, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                        for future in done:
                            future.result()
                except BaseException:
                    abort_event.set()
                    for future in in_flight:
                        future.cancel()
                    raise
        work.progress(force=True)
        status = "completed"
    finally:
        work.finish(status)


def _collect_copy_tasks(
    source: Path,
    target: Path,
    cancellation_event: threading.Event | None,
    *,
    spool: CaptureSpool | None,
    work: FileWork,
    created_dirs: set[Path],
    materialize: bool,
) -> list[tuple[Path, Path, os.stat_result]]:
    """Validate tree safety, record/create directories, and return regular file tasks."""
    check_cancellation(cancellation_event)
    safe_name(source.name)
    with work.phase("metadata"):
        st = source.lstat()
        linked = source.is_symlink() or bool(
            getattr(st, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        )
        directory = stat.S_ISDIR(st.st_mode)
        regular = stat.S_ISREG(st.st_mode)
    if linked:
        raise BackupRestoreError("Backup sources must not contain symbolic links.")
    if regular:
        if materialize:
            parent = target.parent
            with work.phase("metadata"):
                if parent not in created_dirs:
                    parent.mkdir(parents=True, exist_ok=True)
                    created_dirs.add(parent)
        return [(source, target, st)]
    if not directory:
        raise BackupRestoreError("Backup source is not a regular file or directory.")

    tasks: list[tuple[Path, Path, os.stat_result]] = []

    def _walk(src_dir: Path, dst_dir: Path) -> None:
        check_cancellation(cancellation_event)
        with work.phase("metadata"):
            if materialize and dst_dir not in created_dirs:
                dst_dir.mkdir(parents=True, exist_ok=True)
                created_dirs.add(dst_dir)
            if spool is not None:
                spool.record_directory(dst_dir)
        with os.scandir(src_dir) as it:
            for entry in it:
                check_cancellation(cancellation_event)
                safe_name(entry.name)
                with work.phase("metadata"):
                    entry_st = entry.stat(follow_symlinks=False)
                    entry_linked = entry.is_symlink() or bool(
                        getattr(entry_st, "st_file_attributes", 0)
                        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    )
                    entry_dir = entry.is_dir(follow_symlinks=False)
                    entry_reg = entry.is_file(follow_symlinks=False)
                if entry_linked:
                    raise BackupRestoreError(
                        "Backup sources must not contain symbolic links."
                    )
                child_src = src_dir / entry.name
                child_dst = dst_dir / entry.name
                if entry_dir:
                    _walk(child_src, child_dst)
                elif entry_reg:
                    tasks.append((child_src, child_dst, entry_st))
                else:
                    raise BackupRestoreError(
                        "Backup source is not a regular file or directory."
                    )

    _walk(source, target)
    return tasks


def _copy_single_file(
    source: Path,
    target: Path,
    source_stat: os.stat_result,
    *,
    cancellation_event: threading.Event | None,
    abort_event: threading.Event | None,
    hashes: dict[Path, tuple[int, int, str]] | None,
    hashes_lock: threading.Lock,
    inherited_private: bool,
    spool: CaptureSpool | None,
    work: FileWork,
    materialize: bool,
    size_limits: dict[str, int] | None,
) -> None:
    def _check_abort() -> None:
        check_cancellation(cancellation_event)
        if abort_event is not None and abort_event.is_set():
            raise InterruptedError("Backup capture aborted.")

    _check_abort()
    limit = size_limits.get(_norm_path_key(source)) if size_limits else None
    executable = bool(source_stat.st_mode & stat.S_IXUSR)
    expected_size = limit if limit is not None else source_stat.st_size
    timings: dict[str, float] = {}

    def _add(name: str, started: float) -> None:
        timings[name] = timings.get(name, 0.0) + (time.perf_counter() - started)

    started = time.perf_counter()
    stream = source.open("rb")
    _add("source_open", started)
    stream_closed = False

    def _close_source() -> None:
        nonlocal stream_closed
        if not stream_closed:
            stream_closed = True
            closing = time.perf_counter()
            stream.close()
            _add("source_close", closing)

    try:
        initial_chunk = b""
        buffered_complete = False
        data = b""

        if expected_size <= SMALL_FILE_BUFFER_LIMIT:
            if limit is not None:
                parts: list[bytes] = []
                remaining = limit
                while remaining > 0:
                    _check_abort()
                    t_read = time.perf_counter()
                    chunk = stream.read(min(1024 * 1024, remaining))
                    _add("read", t_read)
                    if not chunk:
                        break
                    parts.append(chunk)
                    remaining -= len(chunk)
                if remaining > 0:
                    raise BackupRestoreError(
                        "Live backup source is missing or shorter than reported."
                    )
                data = b"".join(parts) if len(parts) != 1 else parts[0]
                buffered_complete = True
            else:
                _check_abort()
                t_read = time.perf_counter()
                chunk = stream.read(SMALL_FILE_BUFFER_LIMIT + 1)
                _add("read", t_read)
                if len(chunk) <= SMALL_FILE_BUFFER_LIMIT:
                    data = chunk
                    buffered_complete = True
                else:
                    initial_chunk = chunk

        if buffered_complete:
            _close_source()
            _check_abort()
            digest_hex = ""
            if spool is not None or hashes is not None:
                t_hash = time.perf_counter()
                digest_hex = hashlib.sha256(data).hexdigest()
                _add("hash_spool", t_hash)

            mtime_ns: int | None = None
            if materialize:
                t_open = time.perf_counter()
                output = target.open("wb")
                _add("target_open", t_open)
                try:
                    if data:
                        t_write = time.perf_counter()
                        output.write(data)
                        _add("write", t_write)
                finally:
                    t_close = time.perf_counter()
                    output.close()
                    _add("target_close", t_close)
                t_perm = time.perf_counter()
                if not (inherited_private and os.name == "nt"):
                    protect(target)
                if os.name != "nt" and executable:
                    target.chmod(0o700)
                _add("permissions", t_perm)
                if spool is not None or hashes is not None:
                    t_meta = time.perf_counter()
                    mtime_ns = target.stat().st_mtime_ns
                    _add("metadata", t_meta)

            if spool is not None:
                t_spool = time.perf_counter()
                spool.append_bytes(
                    target,
                    data,
                    sha256=digest_hex,
                    executable=executable,
                    mtime_ns=mtime_ns,
                )
                _add("hash_spool", t_spool)

            if hashes is not None and mtime_ns is not None:
                with hashes_lock:
                    hashes[target] = (len(data), mtime_ns, digest_hex)

            work.record_file(bytes_count=len(data), timings=timings)
            return

        # Large-file streaming path (bounded memory, contiguous spool writes).
        target_output: BinaryIO | None = None
        if materialize:
            t_open = time.perf_counter()
            target_output = target.open("wb")
            _add("target_open", t_open)
        try:
            if spool is not None:
                total_bytes, digest_hex, _ = spool.append_stream(
                    target,
                    stream,
                    initial_chunk=initial_chunk,
                    size_limit=limit,
                    executable=executable,
                    cancellation_event=cancellation_event,
                    abort_event=abort_event,
                    target_output=target_output,
                    timings=timings,
                )
            else:
                hasher = hashlib.sha256() if hashes is not None else None
                total_bytes = 0

                def _write_chunk(buf: bytes) -> None:
                    nonlocal total_bytes
                    if not buf:
                        return
                    if target_output is not None:
                        t_write = time.perf_counter()
                        target_output.write(buf)
                        _add("write", t_write)
                    if hasher is not None:
                        t_hash = time.perf_counter()
                        hasher.update(buf)
                        _add("hash_spool", t_hash)
                    total_bytes += len(buf)

                if initial_chunk:
                    _check_abort()
                    _write_chunk(
                        initial_chunk[:limit] if limit is not None else initial_chunk
                    )
                while True:
                    _check_abort()
                    if limit is not None:
                        remaining = limit - total_bytes
                        if remaining <= 0:
                            break
                        to_read = min(1024 * 1024, remaining)
                    else:
                        to_read = 1024 * 1024
                    t_read = time.perf_counter()
                    chunk = stream.read(to_read)
                    _add("read", t_read)
                    if not chunk:
                        break
                    _check_abort()
                    _write_chunk(chunk)
                if limit is not None and total_bytes < limit:
                    raise BackupRestoreError(
                        "Live backup source is missing or shorter than reported."
                    )
                digest_hex = hasher.hexdigest() if hasher is not None else ""
        finally:
            if target_output is not None:
                t_close = time.perf_counter()
                target_output.close()
                _add("target_close", t_close)
    finally:
        _close_source()

    if materialize:
        t_perm = time.perf_counter()
        if not (inherited_private and os.name == "nt"):
            protect(target)
        if os.name != "nt" and executable:
            target.chmod(0o700)
        _add("permissions", t_perm)
        if spool is not None or hashes is not None:
            t_meta = time.perf_counter()
            mtime_ns = target.stat().st_mtime_ns
            _add("metadata", t_meta)
            if spool is not None:
                spool.set_mtime(target, mtime_ns)
            if hashes is not None:
                with hashes_lock:
                    hashes[target] = (total_bytes, mtime_ns, digest_hex)

    work.record_file(bytes_count=total_bytes, timings=timings)


def _fast_tree_scan(
    root: Path, cancellation_event: threading.Event | None = None
) -> list[tuple[Path, bool, os.stat_result]]:
    """Enumerate directory trees quickly using os.scandir with cached stats."""
    check_cancellation(cancellation_event)
    if not root.exists():
        return []
    root_st = root.stat()
    if not root.is_dir():
        return [(root, False, root_st)]

    items: list[tuple[Path, bool, os.stat_result]] = [(root, True, root_st)]

    def _walk(dir_path: Path):
        with os.scandir(dir_path) as it:
            for entry in it:
                check_cancellation(cancellation_event)
                p = dir_path / entry.name
                is_d = entry.is_dir(follow_symlinks=False)
                st = entry.stat(follow_symlinks=False)
                items.append((p, is_d, st))
                if is_d:
                    _walk(p)

    _walk(root)
    items.sort(key=lambda x: x[0])
    return items


def inventory(
    staging: Path,
    components,
    cancellation_event: threading.Event | None = None,
    *,
    hashes: dict[Path, tuple[int, int, str]] | None = None,
    spool: CaptureSpool | None = None,
) -> tuple[list[BackupFile], list[str]]:
    included = [
        component for component, state in components.items() if state == "included"
    ]
    spooled_dirs: dict[Component, set[Path]] = defaultdict(set)
    spooled_files: dict[Component, dict[Path, tuple[int, str, bool]]] = defaultdict(
        dict
    )

    if spool is not None:
        exact_map: dict[str, Component] = {PREFIXES[c]: c for c in included}
        dir_prefixes: list[tuple[str, Component]] = [
            (PREFIXES[c] + "/", c) for c in included
        ]

        def _match(rel: str) -> Component | None:
            comp = exact_map.get(rel)
            if comp is not None:
                return comp
            for prefix_slash, candidate in dir_prefixes:
                if rel.startswith(prefix_slash):
                    return candidate
            return None

        for path in spool.directories:
            check_cancellation(cancellation_event)
            try:
                rel = path.relative_to(staging).as_posix()
            except ValueError:
                continue
            comp = _match(rel)
            if comp is not None:
                spooled_dirs[comp].add(path)

        for path, meta in spool.metadata.items():
            check_cancellation(cancellation_event)
            try:
                rel = path.relative_to(staging).as_posix()
            except ValueError:
                continue
            comp = _match(rel)
            if comp is not None:
                spooled_files[comp][path] = meta

    files = []
    directories = []
    for component in included:
        root = staging / PREFIXES[component]
        entries: dict[
            Path, tuple[bool, int, str | None, bool, os.stat_result | None]
        ] = {}
        for d_path in spooled_dirs.get(component, ()):
            entries[d_path] = (True, 0, None, False, None)
        for f_path, (f_size, f_sha256, f_exec) in spooled_files.get(
            component, {}
        ).items():
            entries[f_path] = (False, f_size, f_sha256, f_exec, None)

        if root.exists():
            for path, is_d, scan_stat in _fast_tree_scan(root, cancellation_event):
                if path not in entries:
                    entries[path] = (
                        is_d,
                        scan_stat.st_size,
                        None,
                        bool(scan_stat.st_mode & stat.S_IXUSR),
                        scan_stat,
                    )

        for path, (is_d, size, spooled_sha, executable, metadata) in sorted(
            entries.items(), key=lambda item: item[0]
        ):
            check_cancellation(cancellation_event)
            name = safe_name(path.relative_to(staging).as_posix())
            if is_d:
                directories.append(name)
            else:
                if spooled_sha is not None:
                    checksum = spooled_sha
                else:
                    cached = hashes.get(path) if hashes is not None else None
                    checksum = (
                        cached[2]
                        if cached is not None
                        and metadata is not None
                        and cached[:2] == (metadata.st_size, metadata.st_mtime_ns)
                        else digest(path, cancellation_event)
                    )
                files.append(
                    BackupFile(
                        path=name,
                        component=component,
                        size=size,
                        sha256=checksum,
                        executable=executable,
                    )
                )
    return files, directories


def verify_staging(
    root,
    manifest,
    components,
    cancellation_event=None,
    stage_callback=None,
    *,
    max_workers: int | None = None,
):
    """Read back staged files with bounded progress and aggregate I/O timings."""
    selected = [item for item in manifest.files if item.component in components]
    workers = resolve_io_workers(max_workers)
    effective_workers = min(workers, len(selected)) if len(selected) > 1 else 1
    work = FileWork(
        "Checking staged restore checksums",
        stage_callback,
        workers=effective_workers,
    )
    status = "failed"

    def _verify_one(item, abort_event: threading.Event) -> None:
        check_cancellation(cancellation_event)
        if abort_event.is_set():
            raise InterruptedError("Staged restore verification aborted.")
        checksum = hashlib.sha256()
        timings: dict[str, float] = {}
        file_bytes = 0
        t_open = time.perf_counter()
        stream = (root / item.path).open("rb")
        timings["open"] = time.perf_counter() - t_open
        try:
            while True:
                check_cancellation(cancellation_event)
                if abort_event.is_set():
                    raise InterruptedError("Staged restore verification aborted.")
                t_read = time.perf_counter()
                chunk = stream.read(1024 * 1024)
                timings["read"] = timings.get("read", 0.0) + (
                    time.perf_counter() - t_read
                )
                if not chunk:
                    break
                check_cancellation(cancellation_event)
                t_hash = time.perf_counter()
                checksum.update(chunk)
                timings["hash"] = timings.get("hash", 0.0) + (
                    time.perf_counter() - t_hash
                )
                file_bytes += len(chunk)
        finally:
            t_close = time.perf_counter()
            stream.close()
            timings["close"] = time.perf_counter() - t_close
        if checksum.hexdigest() != item.sha256:
            raise BackupRestoreError("Staged restore checksum validation failed.")
        work.record_file(bytes_count=file_bytes, timings=timings)

    try:
        work.progress(force=True)
        run_concurrent_tasks(
            selected,
            _verify_one,
            max_workers=workers,
            cancellation_event=cancellation_event,
            thread_name_prefix="bsm-verify-stage",
        )
        work.progress(force=True)
        status = "completed"
        return work.files
    finally:
        work.finish(status)


class UnifiedServerBackups(ManagedBackups):
    """Create and restore unified .bsmbackup snapshots for a server."""

    server: "BedrockServer"
    logger: logging.LoggerAdapter

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    @property
    def server_backup_directory(self) -> str | None:
        root = self.server.settings.get("paths.backups")
        return os.path.join(root, self.server.server_name) if root else None

    def _directory(self) -> str:
        directory = self.server_backup_directory
        if not directory:
            raise ConfigurationError(
                f"Backup directory is not configured for '{self.server.server_name}'."
            )
        return directory

    async def recovery_state(self) -> RestoreRecoveryState:
        journal = RestoreJournal(self.server)
        if not await run_in_thread(journal.path.exists):
            return RestoreRecoveryState(active=False)
        try:
            state = await run_in_thread(journal._load)
            return RestoreRecoveryState(active=True, committed=state["committed"])
        except Exception:
            return RestoreRecoveryState(
                active=True,
                error="Recovery journal needs manual inspection. Preserve its contents.",
            )

    async def recover_pending_restore(self) -> RestoreRecoveryState:
        if self.server.state is None:
            raise BackupRestoreError("Server state is unavailable.")
        async with self.server.operation_lock:
            with self.server.state.servers.maintenance(self.server.server_name).hold():
                await RestoreJournal(self.server).recover()
                return await self.recovery_state()

    @property
    def credentials(self) -> BackupCredentials:
        return BackupCredentials(self.server.settings.config_dir)

    def unpack_snapshot(
        self,
        path: Path,
        destination: Path,
        password: str | None = None,
        cancellation_event: threading.Event | None = None,
        *,
        materialize: bool = True,
        stage_callback=None,
        read_stats=None,
        durable: bool = False,
    ) -> BackupManifest:
        if path.stat().st_size > self.server.settings.get(
            "backups.max_archive_bytes", 1024**4
        ):
            raise BackupRestoreError("Archive exceeds configured size limit.")
        return unpack(
            path,
            destination,
            password,
            max_bytes=self.server.settings.get("backups.max_expanded_bytes", 1024**4),
            max_files=self.server.settings.get("backups.max_files", 1_000_000),
            cancellation_event=cancellation_event,
            materialize=materialize,
            stage_callback=stage_callback,
            read_stats=read_stats,
            durable=durable,
            max_workers=get_io_workers(self.server.settings),
        )

    def resolve_backup(self, identifier: str) -> Path:
        safe_name(identifier)
        if Path(identifier).name != identifier:
            raise BackupRestoreError("Backup ID must be a local filename.")
        root = Path(self._directory()).resolve()
        path = root / identifier
        if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
            raise BackupRestoreError(
                "Backup does not exist in this server's backup directory."
            )
        return path

    def _password(self, path: Path, supplied: str | None) -> str | None:
        info = header(path)
        if not info.encrypted:
            return None
        if supplied is not None:
            return supplied
        try:
            return self.credentials.get(info.key_id).secret.get_secret_value()
        except ConfigurationError as error:
            raise BackupRestoreError(
                "This backup requires its recovery key."
            ) from error

    async def _stage(self, progress, message: str) -> None:
        self.logger.debug("Backup/restore stage: %s", message)
        if progress is not None:
            await progress(message)
        else:
            await report_stage(message)

    async def create_snapshot(
        self,
        *,
        encrypted: bool | None = None,
        purpose: Literal[
            "manual", "pre_start", "pre_update", "pre_restore", "scheduled"
        ] = "manual",
        progress: Callable[[str], Awaitable[None]] | None = None,
        _safety_world: str | None = None,
        _safety_password: str | None = None,
        _schedule_slot: str | None = None,
        mode: BackupMode | None = None,
        components: list[SelectableComponent] | None = None,
    ) -> BackupSummary:
        started = time.monotonic()
        last_stage = "Waiting for backup operation lock"
        original_progress = progress

        async def capture_progress(message: str) -> None:
            nonlocal last_stage
            last_stage = message
            if original_progress is not None:
                await original_progress(message)
            else:
                await report_stage(message)

        try:
            result = await self._create_snapshot(
                encrypted=encrypted,
                purpose=purpose,
                progress=capture_progress,
                _safety_world=_safety_world,
                _safety_password=_safety_password,
                _schedule_slot=_schedule_slot,
                mode=mode,
                components=components,
            )
            self.logger.info(
                "Backup capture completed in %.3f seconds", time.monotonic() - started
            )
            return result
        except asyncio.CancelledError:
            self.logger.warning(
                "Backup capture cancelled during '%s' after %.3f seconds; cancellation may originate from a caller or hook deadline",
                last_stage,
                time.monotonic() - started,
            )
            raise
        except Exception as error:
            log_operation_error(
                self.logger,
                "Backup capture failed during '%s' after %.3f seconds",
                last_stage,
                time.monotonic() - started,
                error=error,
            )
            try:
                async with self.server.operation_lock:
                    value = await run_in_thread(self.catalog.load)
                    value.update(
                        last_failure_at=now(),
                        last_error="Backup capture failed; inspect application logs.",
                    )
                    await run_in_thread(self.catalog.save, value)
            except Exception:
                self.logger.warning(
                    "Could not persist backup failure metadata for '%s'.",
                    self.server.server_name,
                    exc_info=True,
                )
            raise

    async def _create_snapshot(
        self,
        *,
        encrypted: bool | None = None,
        purpose: Literal[
            "manual", "pre_start", "pre_update", "pre_restore", "scheduled"
        ] = "manual",
        progress: Callable[[str], Awaitable[None]] | None = None,
        _safety_world: str | None = None,
        _safety_password: str | None = None,
        _schedule_slot: str | None = None,
        mode: BackupMode | None = None,
        components: list[SelectableComponent] | None = None,
    ) -> BackupSummary:
        import time

        stages: dict[str, float] = {}
        previous_stage: str | None = None
        previous_time = time.monotonic()
        report_progress = progress

        async def track_stage(message: str) -> None:
            nonlocal previous_stage, previous_time
            current = time.monotonic()
            if previous_stage is not None:
                stages[previous_stage] = round((current - previous_time) * 1000, 3)
                self.logger.debug(
                    "Backup stage completed: %s (%.3f ms)",
                    previous_stage,
                    stages[previous_stage],
                )
            previous_stage, previous_time = message, current
            if report_progress is not None:
                await report_progress(message)

        progress = track_stage
        with self.server.operations.scope(
            OperationName.BACKUP_CREATE,
            server_name=self.server.server_name,
            purpose=purpose,
        ) as operation:
            report_operation_stage("backing_up")
            async with self.server.operation_lock:
                await run_in_thread(RestoreJournal(self.server).ensure_clear)
                await self._stage(progress, "Preparing server backup")
                use_encryption = (
                    self.server.settings.get("backups.encryption", False)
                    if encrypted is None
                    else encrypted
                )
                record = None
                if use_encryption:
                    try:
                        record = await run_in_thread(self.credentials.get)
                    except ConfigurationError:
                        if purpose != "pre_restore" or _safety_password is None:
                            raise
                        # Disaster recovery may have only the archive and its kit.
                        # Keep safety data encrypted without persisting that supplied key.
                        record = KeyRecord(
                            key_id=key_id(_safety_password),
                            secret=SecretStr(_safety_password),
                            created_at=now(),
                        )
                root = await run_in_thread(private_directory, Path(self._directory()))
                started = datetime.now(timezone.utc)
                identifier = uuid4()
                filename = (
                    started.strftime("%Y%m%dT%H%M%SZ")
                    + "_"
                    + identifier.hex
                    + ".bsmbackup"
                )
                destination = root / filename
                if _schedule_slot:
                    await run_in_thread(
                        self.catalog.update, filename, schedule_slot=_schedule_slot
                    )
                mode, chosen = selection(self.server.settings, mode, components)
                if purpose == "pre_restore" and mode != "full":
                    mode, chosen = selection(
                        self.server.settings, "selected", list(COMPONENTS[:-1])
                    )
                compression = self.server.settings.get(
                    "backups.compression", "balanced"
                )
                self.logger.info(
                    "Backup capture started: mode=%s components=%s encrypted=%s purpose=%s compression=%s",
                    mode,
                    ",".join(chosen),
                    use_encryption,
                    purpose,
                    compression,
                )
                full = mode == "full"
                server_root = Path(self.server.paths.server_dir)
                if full:
                    if await self.server.is_running(force_scan=True):
                        raise BackupRestoreError(
                            "Stop the server before a full-directory backup."
                        )
                    if await run_in_thread(
                        lambda: root.resolve().is_relative_to(server_root.resolve())
                    ):
                        raise BackupRestoreError(
                            "Full-directory backup storage must be outside the server directory."
                        )
                async with (
                    temporary_directory(
                        prefix=".bsm-capture-", parent=root
                    ) as directory,
                    AsyncExitStack() as capture_resources,
                ):
                    await run_in_thread(private_directory, Path(directory))
                    spool = await capture_resources.enter_async_context(
                        CaptureSpool(Path(directory) / "captured.bin")
                    )
                    staging = Path(directory) / "contents"
                    capture_hashes: dict[Path, tuple[int, int, str]] = {}
                    await run_in_thread(private_directory, staging)
                    states: dict[Component, Literal["included", "absent"]] = {
                        name: "absent" for name in COMPONENTS
                    }
                    async with AsyncExitStack() as locks:
                        for name in sorted(
                            (
                                "server.properties",
                                "allowlist.json",
                                "permissions.json",
                                "config",
                                *PACK_COMPONENTS,
                            )
                        ):
                            await locks.enter_async_context(
                                self.server.get_file_lock(
                                    str(Path(self.server.paths.server_dir) / name)
                                )
                            )
                        capture_warnings = []
                        try:
                            world = await self.server.get_world_name()
                        except Exception:
                            if purpose != "pre_restore" and "world" in chosen:
                                raise
                            world = "unconfigured"
                            capture_warnings.append(
                                "Current properties do not identify an active world. The safety archive preserves configuration; other worlds remain on disk."
                            )
                        if _safety_world is not None:
                            if purpose != "pre_restore":
                                raise BackupRestoreError(
                                    "World overrides are reserved for restore safety captures."
                                )
                            world = _safety_world
                        safe_name(world)
                        if Path(world).name != world:
                            raise BackupRestoreError("Invalid active world name.")
                        from .space import capture_preflight

                        await self._stage(progress, "Checking backup staging space")
                        await run_in_thread(capture_preflight, self, chosen, world)
                        running = await self.server.is_running(force_scan=True)
                        await self._stage(progress, "Capturing server files")
                        source_world = (
                            Path(self.server.paths.server_dir) / "worlds" / world
                        )

                        def _validate_world_source() -> bool:
                            self._safe_target(f"worlds/{world}")
                            if root.resolve().is_relative_to(source_world.resolve()):
                                raise BackupRestoreError(
                                    "Backup storage must be outside the world directory."
                                )
                            if "world" in chosen and source_world.exists():
                                return True
                            if (
                                "world" in chosen
                                and purpose != "pre_restore"
                                and source_world.parent.exists()
                                and any(source_world.parent.iterdir())
                            ):
                                raise BackupRestoreError(
                                    "The active world is unexpectedly missing."
                                )
                            return False

                        copy_workers = get_io_workers(self.server.settings)
                        if await run_in_thread(_validate_world_source):
                            # Validate the tree without following links before Bedrock's live copy.
                            if running:
                                await run_in_thread(self._check_tree, source_world)
                                await self.server.worlds._live_export_world(
                                    world,
                                    "",
                                    capture_directory=str(staging / "world"),
                                    spool=spool,
                                    hashes=capture_hashes,
                                    max_workers=copy_workers,
                                )
                            else:
                                await run_in_thread(
                                    copy_source,
                                    source_world,
                                    staging / "world",
                                    hashes=capture_hashes,
                                    inherited_private=True,
                                    spool=spool,
                                    materialize=False,
                                    max_workers=copy_workers,
                                )
                            states["world"] = "included"
                        sources: tuple[tuple[Component, str], ...] = (
                            ("server.properties", "server.properties"),
                            ("allowlist.json", "allowlist.json"),
                            ("permissions.json", "permissions.json"),
                            ("script_config", "config"),
                            *((name, name) for name in PACK_COMPONENTS),
                        )

                        def _capture_other_components(
                            cancellation_event: threading.Event | None = None,
                        ) -> None:
                            check_cancellation(cancellation_event)
                            if full:
                                full_target = staging / PREFIXES["server_directory"]
                                spool.record_directory(full_target)
                                for entry in server_entries(server_root):
                                    check_cancellation(cancellation_event)
                                    copy_source(
                                        entry,
                                        full_target / entry.name,
                                        cancellation_event,
                                        hashes=capture_hashes,
                                        inherited_private=True,
                                        spool=spool,
                                        materialize=False,
                                        max_workers=copy_workers,
                                    )
                                states["server_directory"] = "included"
                            for component, source_name in sources:
                                check_cancellation(cancellation_event)
                                if component not in chosen:
                                    continue
                                source = (
                                    Path(self.server.paths.server_dir) / source_name
                                )
                                self._safe_target(source_name)
                                if source.is_dir() and root.resolve().is_relative_to(
                                    source.resolve()
                                ):
                                    raise BackupRestoreError(
                                        "Backup storage must be outside captured configuration directories."
                                    )
                                if source.exists() or source.is_symlink():
                                    copy_source(
                                        source,
                                        staging / PREFIXES[component],
                                        cancellation_event,
                                        hashes=capture_hashes,
                                        inherited_private=True,
                                        spool=spool,
                                        materialize=False,
                                        max_workers=copy_workers,
                                    )
                                    states[component] = "included"
                            if "bsm_settings" in chosen:
                                check_cancellation(cancellation_event)
                                settings_path = staging / PREFIXES["bsm_settings"]
                                encoded = (
                                    settings_export(self.server)
                                    .model_dump_json()
                                    .encode("utf-8")
                                )
                                spool.append_bytes(
                                    settings_path,
                                    encoded,
                                    sha256=hashlib.sha256(encoded).hexdigest(),
                                    executable=False,
                                )
                                states["bsm_settings"] = "included"

                        await run_in_thread(_capture_other_components)
                    self.logger.debug(
                        "Reusing streaming hashes from %d captured files",
                        max(len(capture_hashes), len(spool.metadata)),
                    )
                    await self._stage(progress, "Building backup inventory")
                    files, directories = await run_in_thread(
                        inventory,
                        staging,
                        states,
                        hashes=capture_hashes,
                        spool=spool,
                    )
                    self.logger.debug(
                        "Backup inventory complete: files=%d directories=%d bytes=%d",
                        len(files),
                        len(directories),
                        sum(item.size for item in files),
                    )
                    manifest = BackupManifest(
                        backup_id=identifier,
                        created_at=started,
                        capture_started_at=started,
                        capture_finished_at=datetime.now(timezone.utc),
                        bsm_version=get_installed_version(),
                        bedrock_version=await self.server.get_version(),
                        source_server=self.server.server_name,
                        source_world=world,
                        capture_method="live" if running else "offline",
                        reason=purpose,
                        warnings=capture_warnings,
                        source_platform=platform.system(),
                        source_architecture=platform.machine(),
                        mode=mode,
                        selected_components=chosen,
                        components=states,
                        files=files,
                        directories=directories,
                    )
                    await run_in_thread(
                        check_manifest_limits,
                        manifest,
                        self.server.settings.get("backups.max_expanded_bytes", 1024**4),
                        self.server.settings.get("backups.max_files", 1_000_000),
                    )
                    temporary = Path(directory) / "snapshot"
                    password = record.secret.get_secret_value() if record else None
                    await self._stage(progress, "Compressing backup")
                    packed_payload = Path(directory) / "payload.tar.gz"
                    await run_in_thread(spool.flush)
                    await run_in_thread(
                        build_payload,
                        staging,
                        packed_payload,
                        manifest,
                        compression,
                        spool=spool,
                    )
                    await self._stage(
                        progress,
                        (
                            "Encrypting and writing archive"
                            if record
                            else "Writing archive"
                        ),
                    )
                    await run_in_thread(
                        write_archive,
                        staging,
                        temporary,
                        manifest,
                        password,
                        record.key_id if record else None,
                        prepared_payload=packed_payload,
                    )
                    temp_size, payload_bytes = await run_in_thread(
                        lambda: (
                            temporary.stat().st_size,
                            packed_payload.stat().st_size,
                        )
                    )
                    if temp_size > self.server.settings.get(
                        "backups.max_archive_bytes", 1024**4
                    ) or payload_bytes > self.server.settings.get(
                        "backups.max_expanded_bytes", 1024**4
                    ):
                        raise BackupRestoreError(
                            "Backup archive exceeds configured recovery limits."
                        )
                    verify_created = self.server.settings.get(
                        "backups.verify_after_create", False
                    )
                    if verify_created:
                        await self._stage(progress, "Verifying backup archive")
                        verification = Path(directory) / "verify"
                        await run_in_thread(private_directory, verification)
                        await run_in_thread(
                            self.unpack_snapshot, temporary, verification, password
                        )
                    await self._stage(progress, "Validating captured contents")
                    structure_valid = True
                    try:
                        await run_in_thread(
                            self._validate_recovery_contents,
                            staging,
                            manifest,
                            spool=spool,
                        )
                    except Exception:
                        if purpose != "pre_restore":
                            raise
                        structure_valid = False
                    await self._stage(progress, "Publishing backup archive")
                    await run_in_thread(publish_archive, temporary, destination)
                await self._stage(progress, "Recording archive integrity")
                await run_in_thread(
                    self._record_verified,
                    destination,
                    manifest,
                    verified=verify_created,
                    payload_bytes=payload_bytes,
                )
                if not structure_valid:
                    await run_in_thread(
                        self.catalog.update,
                        filename,
                        verification={
                            "status": "failed",
                            "verified_at": now(),
                            "error": "Safety archive preserves damaged configuration; offline extraction may be needed.",
                        },
                    )
                if purpose == "pre_restore":
                    await run_in_thread(
                        self.catalog.update,
                        filename,
                        pinned=True,
                        protected_until=(
                            datetime.now(timezone.utc)
                            + timedelta(
                                hours=self.server.settings.get(
                                    "backups.safety_window_hours", 168
                                )
                            )
                        ).isoformat(),
                    )
                await self._stage(progress, "Copying backup destinations")
                for name, config in self.destination_configs().items():
                    if purpose != "scheduled" and config.get("enabled", True):
                        try:
                            await self.copy_snapshot(filename, name, automatic=True)
                        except BackupRestoreError:
                            self.logger.warning(
                                "Backup created locally; destination copy requires attention."
                            )
                await track_stage("Finalizing backup")
                catalog_state = await run_in_thread(self.catalog.load)
                catalog_state["archives"][filename]["stage_durations_ms"] = stages
                catalog_state["last_error"] = None
                await run_in_thread(self.catalog.save, catalog_state)
                operation.finish(
                    "completed",
                    scope=(
                        "server_snapshot",
                        f"archive:{filename}",
                        *(
                            name
                            for name, state in states.items()
                            if state == "included"
                        ),
                    ),
                )
                await self._notify_backup(filename, "capture", "completed")
                await self._stage(progress, "Applying backup retention")
                try:
                    retention = await self.prune_snapshots()
                except Exception as error:
                    log_operation_error(
                        self.logger, "Backup created but retention failed", error=error
                    )
                    from ..failures import classify_failure

                    retention = CleanupResult(
                        failures={filename: classify_failure(error).error}
                    )
                if retention.failures:
                    self.logger.warning(
                        "Backup created; retention could not remove %s archives.",
                        len(retention.failures),
                    )
                metadata = (await run_in_thread(self.catalog.load))["archives"][
                    filename
                ]
                dest_size = await run_in_thread(lambda: destination.stat().st_size)
                return BackupSummary(
                    verification=metadata.get("verification", {}),
                    stage_durations_ms=metadata.get("stage_durations_ms", {}),
                    pinned=metadata.get("pinned", False),
                    protected_until=metadata.get("protected_until"),
                    purpose=purpose,
                    copies=metadata.get("copies", {}),
                    backup_id=filename,
                    filename=filename,
                    size=dest_size,
                    encrypted=bool(record),
                    key_id=record.key_id if record else None,
                    manifest=manifest,
                    error=(
                        "Retention could not remove some older backups."
                        if retention.failures
                        else None
                    ),
                )

    @staticmethod
    def _check_tree(source: Path, cancellation_event=None) -> None:
        check_cancellation(cancellation_event)
        if is_link(source):
            raise BackupRestoreError("Backup sources must not contain symbolic links.")
        safe_name(source.name)
        if source.is_dir():
            for child in source.iterdir():
                UnifiedServerBackups._check_tree(child, cancellation_event)
        elif not source.is_file():
            raise BackupRestoreError("Backup sources must be regular files.")

    async def can_reuse_sequence_snapshot(self, *, mode=None, components=None) -> bool:
        """Require a complete capture covering every component currently present."""
        from ..events.operations import OperationResultQuery

        async with self.server.operation_lock:
            _, chosen = selection(self.server.settings, mode, components)
            required = set(chosen) & {"bsm_settings", "server_directory"}
            try:
                world = await self.server.get_world_name()
                sources = {
                    "world": f"worlds/{world}",
                    "server.properties": "server.properties",
                    "allowlist.json": "allowlist.json",
                    "permissions.json": "permissions.json",
                    "script_config": "config",
                }
                if any(c in chosen for c in PACK_COMPONENTS):
                    sources.update({name: name for name in PACK_COMPONENTS})

                def _check_required_sources() -> bool:
                    for component, name in sources.items():
                        target = self._safe_target(name)
                        if component in chosen and target.exists():
                            if is_link(target):
                                return False
                            required.add(component)
                    return True

                if not await run_in_thread(_check_required_sources):
                    return False
            except Exception:
                return False
            metadata = (await run_in_thread(self.catalog.load))["archives"]
            for item in self.server.operations.results(
                OperationResultQuery(
                    name=OperationName.BACKUP_CREATE,
                    server_name=self.server.server_name,
                    status="finished",
                    outcome="completed",
                )
            ):
                if "server_snapshot" not in item.scope or not (
                    required.issubset(item.scope)
                    or (
                        "server_directory" in item.scope
                        and "server_directory" not in required
                        and (
                            "bsm_settings" not in required
                            or "bsm_settings" in item.scope
                        )
                    )
                ):
                    continue
                for marker in item.scope:
                    if not marker.startswith("archive:"):
                        continue
                    identifier = marker.removeprefix("archive:")
                    try:
                        path, current = await run_in_thread(
                            lambda ident=identifier: (
                                p := self.resolve_backup(ident),
                                p.stat(),
                            )
                        )
                        record = metadata.get(identifier, {})
                        verified = record.get("verification", {}).get("status")
                        if (
                            verified == "verified"
                            or (
                                record.get("capture_validated", False)
                                and verified != "failed"
                            )
                        ) and record.get("fingerprint") == [
                            current.st_size,
                            current.st_mtime_ns,
                        ]:
                            return True
                    except (BackupRestoreError, OSError):
                        continue
            return False

    async def inspect_snapshot(
        self, identifier: str, recovery_key: str | None = None
    ) -> BackupSummary:
        async with self.server.operation_lock:
            path = await run_in_thread(self.resolve_backup, identifier)
            password = await run_in_thread(self._password, path, recovery_key)
            async with temporary_directory(
                prefix=".bsm-inspect-", parent=path.parent
            ) as directory:
                manifest = await backup_worker(
                    self.unpack_snapshot,
                    path,
                    Path(directory),
                    password,
                    materialize=False,
                )
            info, size = await run_in_thread(
                lambda: (header(path), path.stat().st_size)
            )
            return BackupSummary(
                backup_id=identifier,
                filename=identifier,
                size=size,
                encrypted=info.encrypted,
                key_id=info.key_id,
                manifest=manifest,
            )

    async def list_snapshots(self) -> list[BackupSummary]:
        root = Path(self._directory())

        def scan():
            if not root.exists():
                return []
            entries = []
            for path in sorted(root.glob("*.bsmbackup"), reverse=True):
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    entries.append((path, path.stat()))
                except FileNotFoundError:
                    continue
            return entries

        result = []
        catalog = await run_in_thread(self.catalog.load)
        for path, metadata_stat in await run_in_thread(scan):
            metadata = dict(catalog["archives"].get(path.name, {}))
            if metadata.get("fingerprint") != [
                metadata_stat.st_size,
                metadata_stat.st_mtime_ns,
            ]:
                metadata.pop("verification", None)
            drill = metadata.get("drill")
            if (
                drill
                and drill.get("status") == "passed"
                and drill.get("fingerprint")
                != [
                    metadata_stat.st_size,
                    metadata_stat.st_mtime_ns,
                ]
            ):
                metadata.pop("drill", None)
            try:
                info = await run_in_thread(header, path)
                result.append(
                    BackupSummary(
                        backup_id=path.name,
                        filename=path.name,
                        created_at=metadata.get("created_at"),
                        drill=metadata.get("drill"),
                        size=metadata_stat.st_size,
                        verification=metadata.get("verification", {}),
                        stage_durations_ms=metadata.get("stage_durations_ms", {}),
                        pinned=metadata.get("pinned", False),
                        protected_until=metadata.get("protected_until"),
                        purpose=metadata.get("purpose"),
                        copies=metadata.get("copies", {}),
                        label=metadata.get("label", ""),
                        notes=metadata.get("notes", ""),
                        origin=metadata.get("origin", "captured"),
                        encrypted=info.encrypted,
                        key_id=info.key_id,
                        error=metadata.get("metadata_error"),
                    )
                )
            except BackupRestoreError:
                result.append(
                    BackupSummary(
                        backup_id=path.name,
                        filename=path.name,
                        created_at=metadata.get("created_at"),
                        drill=metadata.get("drill"),
                        size=metadata_stat.st_size,
                        encrypted=False,
                        verification=metadata.get("verification", {}),
                        stage_durations_ms=metadata.get("stage_durations_ms", {}),
                        pinned=metadata.get("pinned", False),
                        protected_until=metadata.get("protected_until"),
                        purpose=metadata.get("purpose"),
                        copies=metadata.get("copies", {}),
                        label=metadata.get("label", ""),
                        notes=metadata.get("notes", ""),
                        origin=metadata.get("origin", "captured"),
                        error="Invalid backup header.",
                    )
                )
        return result

    async def prune_snapshots(self) -> CleanupResult:
        return await self.prune_managed_snapshots()

    def _destinations(
        self, staging: Path, manifest: BackupManifest, components: list[Component]
    ) -> tuple[dict[Component, str], list[str]]:
        try:
            return self._validated_destinations(staging, manifest, components)
        except BackupRestoreError:
            raise
        except Exception as error:
            raise BackupRestoreError(
                "Selected configuration is invalid or cannot be read."
            ) from error

    def _validated_destinations(
        self, staging: Path, manifest: BackupManifest, components: list[Component]
    ) -> tuple[dict[Component, str], list[str]]:
        if (
            not components
            or len(set(components)) != len(components)
            or any(
                c not in COMPONENTS or manifest.components.get(c) != "included"
                for c in components
            )
        ):
            raise BackupRestoreError(
                "Select available backup components without duplicates."
            )
        if "bsm_settings" in components:
            exported = ServerSettingsExport.model_validate_json(
                (staging / PREFIXES["bsm_settings"]).read_bytes()
            )
            validator = getattr(self.server.storage, "custom_settings_validator", None)
            if validator is not None:
                validator(
                    "server",
                    self.server.configuration.snapshot().custom,
                    exported.custom,
                    self.server.server_name,
                )
        if "server_directory" in components:
            if (manifest.source_platform, manifest.source_architecture) != (
                platform.system(),
                platform.machine(),
            ):
                raise BackupRestoreError(
                    "Full-directory restore requires the same operating system and architecture."
                )
            if any(c not in ("server_directory", "bsm_settings") for c in components):
                raise BackupRestoreError(
                    "Full-directory restore cannot be combined with individual file components."
                )
            if (
                manifest.bedrock_version
                != self.server.configuration.snapshot().installed_version
            ):
                raise BackupRestoreError(
                    "Full-directory restore requires the same installed Bedrock version."
                )
            return {
                c: ("." if c == "server_directory" else "BSM server settings")
                for c in components
            }, [
                *manifest.warnings,
                "Full-directory restore replaces all server files and worlds. The server must be stopped.",
            ]
        properties = (
            staging / PREFIXES["server.properties"]
            if "server.properties" in components
            else Path(self.server.paths.server_properties_path)
        )
        world = (
            self._read_world(properties)
            if "world" in components or "server.properties" in components
            else manifest.source_world
        )
        if manifest.reason == "pre_restore" and "world" in components:
            world = manifest.source_world
            if Path(safe_name(world)).name != world:
                raise BackupRestoreError("Invalid safety world destination.")
        warnings = list(manifest.warnings)
        if manifest.source_server != self.server.server_name:
            warnings.append(
                "This backup came from a different server. The destination identity will be preserved."
            )
        if (
            manifest.bedrock_version
            != self.server.configuration.snapshot().installed_version
        ):
            warnings.append(
                "Bedrock versions differ. BSM will not install or downgrade the executable."
            )
        if (
            "world" not in components
            and "server.properties" in components
            and not (Path(self.server.paths.server_dir) / "worlds" / world).is_dir()
        ):
            if manifest.components["world"] == "included":
                raise BackupRestoreError(
                    "Restored properties would select a missing world. Include the world component."
                )
            warnings.append(
                "This backup contains no generated world. Bedrock may generate one at next start."
            )
        if "world" in components and "server.properties" not in components:
            warnings.append(
                "The backup world will replace the destination's current active world."
            )
        if "script_config" in components:
            warnings.append(
                "Script configuration replaces the complete config directory, including secrets and module permissions."
            )
        if any(
            component in components
            for component in ("permissions.json", "allowlist.json", "bsm_settings")
        ):
            warnings.append(
                "Selected settings may change player access, operator permissions, automatic startup, or custom secrets. Sensitive values are hidden in this review."
            )
        targets: dict[Component, str] = {}
        for component in components:
            targets[component] = (
                f"worlds/{world}"
                if component == "world"
                else (
                    "config"
                    if component == "script_config"
                    else (
                        "BSM server settings"
                        if component == "bsm_settings"
                        else component
                    )
                )
            )
            if component != "bsm_settings":
                self._safe_target(targets[component])
        for component in ("allowlist.json", "permissions.json"):
            if component in components:
                if not isinstance(
                    json.loads((staging / PREFIXES[component]).read_bytes()), list
                ):
                    raise BackupRestoreError("Invalid player access configuration.")
        if "bsm_settings" in components:
            ServerSettingsExport.model_validate_json(
                (staging / PREFIXES["bsm_settings"]).read_bytes()
            )
        if "world" in components and not any(
            (staging / "world" / name).is_file() for name in ("level.dat", "level.txt")
        ):
            raise BackupRestoreError("Backup world metadata is missing.")
        return targets, warnings

    @staticmethod
    def _read_world_text(text: str) -> str:
        world = None
        for line in text.splitlines():
            if line.strip().startswith("level-name="):
                world = line.strip().partition("=")[2].strip()
        if not world or Path(safe_name(world)).name != world:
            raise BackupRestoreError("Properties do not identify a valid world.")
        return world

    @classmethod
    def _read_world(cls, properties: Path) -> str:
        return cls._read_world_text(properties.read_text(encoding="utf-8-sig"))

    def _component_target(self, component, name):
        if component == "server_directory" and name == ".":
            return Path(self.server.paths.server_dir).resolve()
        return self._safe_target(name)

    def _comparison_paths(self, component, target, cancellation_event=None):
        if component == "server_directory":
            paths = []
            for entry in server_entries(target):
                self._check_tree(entry, cancellation_event)
                paths.extend(sorted(tree_paths(entry, cancellation_event)))
            return paths
        self._check_tree(target, cancellation_event) if target.exists() else None
        return sorted(tree_paths(target, cancellation_event))

    def _safe_target(self, name: str) -> Path:
        safe_name(name)
        root = Path(self.server.paths.server_dir).resolve()
        target = root / name
        if target.resolve() != target or any(
            parent.is_symlink()
            for parent in (Path(self.server.paths.server_dir), *target.parents)
            if parent != root.parent
        ):
            raise BackupRestoreError("Restore destination contains a symbolic link.")
        return target

    def _plan_token(
        self,
        path: Path,
        targets: dict[Component, str],
        cancellation_event=None,
        *,
        hashes=None,
    ) -> tuple[str, int]:
        check_cancellation(cancellation_event)
        state = {
            "archive": digest(path, cancellation_event),
            "targets": targets,
            "installed_version": self.server.configuration.snapshot().installed_version,
            "settings": settings_export(self.server).model_dump(mode="json"),
        }

        io_workers = get_io_workers(self.server.settings)
        hashes_lock = threading.Lock()

        def checksum(source):
            value = digest(source, cancellation_event)
            if hashes is not None:
                metadata = source.stat()
                with hashes_lock:
                    hashes[source] = (metadata.st_size, metadata.st_mtime_ns, value)
            return value

        fingerprints: dict[Component, list[tuple[str, str, int]] | bool] = {}
        recovery_size = 0
        for component, name in targets.items():
            check_cancellation(cancellation_event)
            if component == "bsm_settings":
                continue
            target = self._component_target(component, name)
            paths = self._comparison_paths(component, target, cancellation_event)
            file_paths = [p for p in paths if p.is_file()]
            recovery_size += sum(p.stat().st_size for p in file_paths)
            # World contents naturally change while running; bind its destination identity instead.
            if component != "world":

                def _fingerprint(
                    source_path: Path, abort_event: threading.Event
                ) -> tuple[str, str, int]:
                    check_cancellation(cancellation_event)
                    if abort_event.is_set():
                        raise InterruptedError("Restore plan fingerprinting aborted.")
                    return (
                        str(source_path.relative_to(target.parent)),
                        checksum(source_path),
                        source_path.stat().st_mode & 0o100,
                    )

                fingerprints[component] = run_concurrent_tasks(
                    file_paths,
                    _fingerprint,
                    max_workers=io_workers,
                    cancellation_event=cancellation_event,
                    thread_name_prefix="bsm-plan-hash",
                    collect_results=True,
                )
            else:
                fingerprints[component] = target.exists()
        state["files"] = fingerprints
        return (
            hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest(),
            recovery_size,
        )

    async def plan_restore(
        self,
        identifier: str,
        components: list[Component],
        recovery_key: str | None = None,
        *,
        dry_run: bool = False,
        _all_components: bool = False,
    ) -> RestorePlan:
        async with self.server.operation_lock:
            await run_in_thread(RestoreJournal(self.server).ensure_clear)
            if "server_directory" in components and await self.server.is_running(
                force_scan=True
            ):
                raise BackupRestoreError(
                    "Stop the server before reviewing a full-directory restore."
                )
            path = await run_in_thread(self.resolve_backup, identifier)
            password = await run_in_thread(self._password, path, recovery_key)
            from .space import existing_parent, restore_capacity

            target_root = Path(self.server.paths.server_dir)
            if dry_run:
                await report_stage("Testing isolated restore extraction")
            staging_parent = (
                await run_in_thread(existing_parent, target_root)
                if dry_run
                else path.parent
            )
            async with temporary_directory(
                prefix=".bsm-dry-run-" if dry_run else ".bsm-plan-",
                parent=staging_parent,
            ) as directory:
                staging = Path(directory)
                manifest = await backup_worker(
                    self.unpack_snapshot, path, staging, password, durable=dry_run
                )
                if _all_components:
                    components = [
                        name
                        for name, state in manifest.components.items()
                        if state == "included"
                    ]
                if "server_directory" in components and await self.server.is_running(
                    force_scan=True
                ):
                    raise BackupRestoreError(
                        "Stop the server before reviewing a full-directory restore."
                    )
                targets, warnings = await run_in_thread(
                    self._destinations, staging, manifest, components
                )
                await report_stage("Checking restore destinations")
                current_hashes: dict[Path, tuple[int, int, str]] = {}
                token, old_bytes = await backup_worker(
                    self._plan_token, path, targets, hashes=current_hashes
                )
                volumes = await run_in_thread(restore_capacity, self, manifest, targets)
                checked = 0
                io_workers = get_io_workers(self.server.settings)
                if dry_run and all(volume.sufficient for volume in volumes):
                    # Materialize once on the destination filesystem, then read it back.
                    await report_stage("Checking staged restore checksums")
                    checked = await backup_worker(
                        verify_staging,
                        staging,
                        manifest,
                        components,
                        max_workers=io_workers,
                    )
                await report_stage("Comparing restore contents")
                changes, counts, settings = await backup_worker(
                    self.restore_comparison,
                    staging,
                    targets,
                    manifest=manifest,
                    hashes=current_hashes,
                    max_workers=io_workers,
                )
                plan = RestorePlan(
                    backup_id=identifier,
                    token=token,
                    components=components,
                    destinations=targets,
                    warnings=warnings,
                    required_bytes=sum(v.required_bytes for v in volumes),
                    volumes=volumes,
                    sufficient_space=all(v.sufficient for v in volumes),
                    dry_run=dry_run,
                    checked_files=checked,
                    changes=changes,
                    change_counts=counts,
                    setting_changes=settings,
                    changes_truncated=sum(counts.values()) > len(changes),
                )
                from .reports import record_review

                await run_in_thread(record_review, self, plan)
                return plan

    async def restore_snapshot(
        self,
        identifier: str,
        components: list[Component],
        token: str,
        recovery_key: str | None = None,
        *,
        stop_server=None,
        start_server=None,
        restart: bool = True,
        progress=None,
    ) -> RestoreResult:
        if self.server.state is None:
            raise BackupRestoreError("Server state is unavailable.")
        async with self.server.operation_lock:
            with self.server.state.servers.maintenance(self.server.server_name).hold():
                from .reports import record_outcome

                try:
                    result = await self._restore_snapshot(
                        identifier,
                        components,
                        token,
                        recovery_key,
                        stop_server=stop_server,
                        start_server=start_server,
                        restart=restart,
                        progress=progress,
                    )
                except BaseException as error:
                    await record_outcome(self, identifier, components, error=error)
                    raise
                await record_outcome(self, identifier, components, result=result)
                return result

    async def _restore_snapshot(
        self,
        identifier: str,
        components: list[Component],
        token: str,
        recovery_key: str | None = None,
        *,
        stop_server=None,
        start_server=None,
        restart: bool = True,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> RestoreResult:
        async with self.server.operation_lock:
            await self._stage(progress, "Validating selected backup")
            journal = RestoreJournal(self.server)
            await run_in_thread(journal.ensure_clear)
            path = await run_in_thread(self.resolve_backup, identifier)
            password = await run_in_thread(self._password, path, recovery_key)
            root = Path(self.server.paths.server_dir)
            await run_in_thread(root.mkdir, parents=True, exist_ok=True)
            async with temporary_directory(
                prefix=".bsm-restore-stage-", parent=root
            ) as directory:
                staging = Path(directory)
                manifest = await backup_worker(
                    self.unpack_snapshot, path, staging, password, durable=True
                )
                targets, _ = await run_in_thread(
                    self._destinations, staging, manifest, components
                )
                current, old_bytes = await backup_worker(
                    self._plan_token, path, targets
                )
                if current != token:
                    raise BackupRestoreError(
                        "Restore plan is stale. Review a new plan before restoring."
                    )
                from .space import restore_capacity

                capacity = await run_in_thread(
                    restore_capacity, self, manifest, targets, staged=True
                )
                if not all(volume.sufficient for volume in capacity):
                    raise BackupRestoreError(
                        "Insufficient space on the server or backup volume for staging and a safety archive."
                    )
                was_running = await self.server.is_running(force_scan=True)
                await self._stage(progress, "Preparing restore recovery")
                if was_running:
                    if stop_server is None:
                        raise BackupRestoreError("Stop the server before restoring.")
                    await self._stage(progress, "Stopping Minecraft server")
                    await stop_server()
                    if await self.server.is_running(force_scan=True):
                        raise BackupRestoreError("The server did not stop.")
                await run_in_thread(
                    self.catalog.update,
                    identifier,
                    protected_until=(
                        datetime.now(timezone.utc)
                        + timedelta(
                            hours=self.server.settings.get(
                                "backups.safety_window_hours", 168
                            )
                        )
                    ).isoformat(),
                )
                await self._stage(
                    progress, "Creating protected pre-restore safety backup"
                )
                archive_header = await run_in_thread(header, path)
                safety = await self.create_snapshot(
                    purpose="pre_restore",
                    mode="full" if "server_directory" in targets else "selected",
                    _safety_password=password if archive_header.encrypted else None,
                    _safety_world=(
                        Path(targets["world"]).name if "world" in targets else None
                    ),
                    encrypted=archive_header.encrypted
                    or self.server.settings.get("backups.encryption", False),
                )
                # Safety capture is independent from the recovery journal and survives a successful restore.
                async with AsyncExitStack() as locks:
                    full = "server_directory" in targets

                    def _prepare_replacements() -> list[tuple[str, Path | None]]:
                        if full:
                            full_source = staging / PREFIXES["server_directory"]
                            entries = {p.name for p in server_entries(root)} | {
                                p.name for p in server_entries(full_source)
                            }
                            items: list[tuple[str, Path | None]] = [
                                (
                                    name,
                                    (
                                        full_source / name
                                        if (full_source / name).exists()
                                        else None
                                    ),
                                )
                                for name in sorted(entries)
                            ]
                        else:
                            items = [
                                (target, staging / PREFIXES[c])
                                for c, target in targets.items()
                                if c != "bsm_settings"
                            ]
                        for name, _ in items:
                            self._safe_target(name)
                        return items

                    replacements = await run_in_thread(_prepare_replacements)
                    for name, _ in replacements:
                        await locks.enter_async_context(
                            self.server.get_file_lock(str(root / name))
                        )
                    await run_in_thread(
                        journal.begin,
                        [name for name, _ in replacements],
                        "bsm_settings" in components,
                        full,
                    )
                    try:
                        await self._stage(progress, "Restoring selected components")
                        for index, (_, source) in enumerate(replacements):
                            await run_in_thread(journal.replace, index, source)
                        if "bsm_settings" in components:
                            raw_settings = await run_in_thread(
                                (staging / PREFIXES["bsm_settings"]).read_bytes
                            )
                            exported = ServerSettingsExport.model_validate_json(
                                raw_settings
                            )
                            await apply_settings(
                                self.server, exported, commit=journal.commit
                            )
                        else:
                            await run_in_thread(journal.commit)
                    except BaseException as error:
                        import asyncio

                        committed = await run_in_thread(
                            lambda: journal.record.exists()
                            and journal._load()["committed"]
                        )
                        recovery = asyncio.create_task(journal.recover())
                        try:
                            while not recovery.done():
                                try:
                                    await asyncio.shield(recovery)
                                except asyncio.CancelledError:
                                    continue
                            recovery.result()
                        except Exception as recovery_error:
                            log_operation_error(
                                self.logger,
                                "Restore recovery failed",
                                error=recovery_error,
                            )
                            if committed:
                                return RestoreResult(
                                    restored=components,
                                    cleanup_warning="Restore committed; recovery journal cleanup requires attention. The server remains stopped.",
                                )
                            raise BackupRestoreError(
                                "Restore failed and recovery is incomplete. The server remains stopped; retain its recovery journal."
                            ) from error
                        if committed:
                            return RestoreResult(
                                restored=components,
                                cleanup_warning="Restore committed before completion was interrupted. The server remains stopped.",
                            )
                        raise
                cleanup_warning = None
                try:
                    await run_in_thread(
                        self.catalog.update,
                        safety.backup_id,
                        pinned=safety.verification.status == "failed",
                        protected_until=(
                            datetime.now(timezone.utc)
                            + timedelta(
                                hours=self.server.settings.get(
                                    "backups.safety_window_hours", 168
                                )
                            )
                        ).isoformat(),
                    )
                except Exception as error:
                    log_operation_error(
                        self.logger,
                        "Restore safety metadata update failed",
                        error=error,
                    )
                    cleanup_warning = "Data restored; safety archive protection metadata needs attention. Its pin remains in place."
                try:
                    await run_in_thread(shutil.rmtree, journal.path)
                except OSError as error:
                    log_operation_error(
                        self.logger, "Restore journal cleanup failed", error=error
                    )
                    cleanup_warning = "Restore committed; recovery journal cleanup will be retried at startup."
                restarted = False
                restart_error = None
                if was_running and restart and start_server is not None:
                    await self._stage(progress, "Starting Minecraft server")
                    try:
                        await start_server()
                        restarted = await self.server.is_running(force_scan=True)
                        if not restarted:
                            restart_error = "Server start was skipped or cancelled."
                    except Exception as error:
                        log_operation_error(
                            self.logger,
                            "Restore completed but restart failed",
                            error=error,
                        )
                        restart_error = "Data restored successfully, but the server could not restart."
                return RestoreResult(
                    restored=components,
                    safety_backup_id=safety.backup_id,
                    restarted=restarted,
                    restart_error=restart_error,
                    cleanup_warning=cleanup_warning,
                )
