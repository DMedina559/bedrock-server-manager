"""Concurrent staging, inventory hashing, and staging verification for backups."""

import hashlib
import os
import stat
import threading
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import BinaryIO

from ...credentials import protect
from ...error import BackupRestoreError
from ...foundation.concurrency import check_cancellation
from ...foundation.io import (
    DEFAULT_IO_WORKERS,
    MAX_IO_WORKERS,
    resolve_io_workers,
    run_concurrent_tasks,
)
from .archive import digest, safe_name
from .models import PREFIXES, BackupFile, Component
from .spool import CaptureSpool
from .work import FileWork, tree_paths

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


def _open_private_write(path: Path, *, executable: bool = False) -> BinaryIO:
    if os.name != "nt":
        mode = 0o700 if executable else 0o600
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        return os.fdopen(fd, "wb")
    return path.open("wb")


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
                    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    created_dirs.add(parent)
        return [(source, target, st)]
    if not directory:
        raise BackupRestoreError("Backup source is not a regular file or directory.")

    tasks: list[tuple[Path, Path, os.stat_result]] = []

    def _walk(src_dir: Path, dst_dir: Path) -> None:
        check_cancellation(cancellation_event)
        with work.phase("metadata"):
            if materialize and dst_dir not in created_dirs:
                dst_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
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
                output = _open_private_write(target, executable=executable)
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
            target_output = _open_private_write(target, executable=executable)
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


def sync_tree(
    path: Path,
    cancellation_event: threading.Event | None = None,
    *,
    stage_callback=None,
    include_files: bool = True,
    max_workers: int | None = None,
) -> None:
    """Flush replacement files, or only directories after durable writes."""
    workers = resolve_io_workers(max_workers) if include_files else 1
    work = FileWork(
        "Flushing restore files" if include_files else "Flushing restore directories",
        stage_callback,
        workers=workers,
    )
    status = "failed"
    try:
        work.progress(force=True)
        with work.phase("metadata"):
            paths = list(tree_paths(path, cancellation_event))
        if include_files:
            file_items: list[tuple[Path, int]] = []
            for item in paths:
                check_cancellation(cancellation_event)
                with work.phase("metadata"):
                    if item.is_file():
                        file_items.append((item, item.stat().st_size))

            def _sync_file(
                entry: tuple[Path, int], abort_event: threading.Event
            ) -> None:
                item, size = entry
                check_cancellation(cancellation_event)
                if abort_event.is_set():
                    raise InterruptedError("File sync aborted.")
                timings: dict[str, float] = {}
                t_open = time.perf_counter()
                if os.name != "nt":
                    fd = os.open(item, os.O_RDONLY)
                    timings["open"] = time.perf_counter() - t_open
                    try:
                        t_sync = time.perf_counter()
                        os.fsync(fd)
                        timings["fsync"] = time.perf_counter() - t_sync
                    finally:
                        t_close = time.perf_counter()
                        os.close(fd)
                        timings["close"] = time.perf_counter() - t_close
                else:
                    stream = item.open("r+b")
                    timings["open"] = time.perf_counter() - t_open
                    try:
                        t_sync = time.perf_counter()
                        os.fsync(stream.fileno())
                        timings["fsync"] = time.perf_counter() - t_sync
                    finally:
                        t_close = time.perf_counter()
                        stream.close()
                        timings["close"] = time.perf_counter() - t_close
                work.record_file(bytes_count=size, timings=timings)

            run_concurrent_tasks(
                file_items,
                _sync_file,
                max_workers=workers,
                cancellation_event=cancellation_event,
                thread_name_prefix="bsm-sync-tree",
            )
        if os.name != "nt":
            for item in reversed(paths):
                check_cancellation(cancellation_event)
                with work.phase("metadata"):
                    directory = item.is_dir()
                if directory:
                    with work.phase("directory_open"):
                        descriptor = os.open(item, os.O_RDONLY)
                    try:
                        with work.phase("directory_fsync"):
                            os.fsync(descriptor)
                    finally:
                        with work.phase("directory_close"):
                            os.close(descriptor)
                work.progress()
        work.progress(force=True)
        status = "completed"
    finally:
        work.finish(status)
