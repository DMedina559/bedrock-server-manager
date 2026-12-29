import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, List, TypeVar

from .concurrency import check_cancellation, run_in_thread

DEFAULT_IO_WORKERS = min(8, max(4, os.cpu_count() or 4))
MAX_IO_WORKERS = 32
_T = TypeVar("_T")
_R = TypeVar("_R")


def resolve_io_workers(configured: int | None = None) -> int:
    """Resolve bulk file I/O concurrency (0/None = auto, 1 = sequential HDD mode)."""
    if configured is None or configured <= 0:
        return DEFAULT_IO_WORKERS
    return min(MAX_IO_WORKERS, int(configured))


def get_io_workers(settings: Any = None) -> int:
    """Read ``general.io_workers`` from a settings object, defaulting to auto."""
    if settings is None:
        return DEFAULT_IO_WORKERS
    try:
        configured = settings.get("general.io_workers", 0)
    except Exception:
        configured = 0
    return resolve_io_workers(configured)


def run_concurrent_tasks(
    items: Iterable[_T],
    worker_fn: Callable[[_T, threading.Event], _R],
    *,
    max_workers: int | None = None,
    cancellation_event: threading.Event | None = None,
    max_in_flight_factor: int = 8,
    thread_name_prefix: str = "bsm-io",
    collect_results: bool = False,
) -> list[_R]:
    """Run I/O tasks sequentially (workers=1) or in a bounded thread pool."""
    task_list = list(items)
    if not task_list:
        return []
    workers = resolve_io_workers(max_workers)
    effective_workers = min(workers, len(task_list)) if len(task_list) > 1 else 1
    abort_event = threading.Event()

    if effective_workers <= 1:
        results: list[_R] = []
        for item in task_list:
            check_cancellation(cancellation_event)
            result = worker_fn(item, abort_event)
            if collect_results:
                results.append(result)
        return results

    max_in_flight = max(effective_workers, effective_workers * max_in_flight_factor)
    ordered_results: list[Any] = [None] * len(task_list) if collect_results else []
    with ThreadPoolExecutor(
        max_workers=effective_workers,
        thread_name_prefix=thread_name_prefix,
    ) as executor:
        in_flight: dict[Future[_R], int] = {}
        task_iter = enumerate(task_list)
        try:
            while True:
                check_cancellation(cancellation_event)
                while len(in_flight) < max_in_flight:
                    try:
                        idx, item = next(task_iter)
                    except StopIteration:
                        break
                    in_flight[executor.submit(worker_fn, item, abort_event)] = idx
                if not in_flight:
                    break
                done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for future in done:
                    idx = in_flight.pop(future)
                    result = future.result()
                    if collect_results:
                        ordered_results[idx] = result
        except BaseException:
            abort_event.set()
            for future in in_flight:
                future.cancel()
            raise
    return ordered_results


def copy_tree_concurrent(
    source: str | Path,
    target: str | Path,
    cancellation_event: threading.Event | None = None,
    *,
    max_workers: int | None = None,
) -> None:
    """Copy a directory tree with pre-created dirs and bounded concurrent file copies."""
    src_root = Path(source)
    dst_root = Path(target)
    dst_root.mkdir(parents=True, exist_ok=True)
    file_pairs: list[tuple[Path, Path]] = []

    def _walk(src_dir: Path, dst_dir: Path) -> None:
        check_cancellation(cancellation_event)
        with os.scandir(src_dir) as it:
            for entry in it:
                check_cancellation(cancellation_event)
                child_src = src_dir / entry.name
                child_dst = dst_dir / entry.name
                if entry.is_dir(follow_symlinks=False):
                    child_dst.mkdir(parents=True, exist_ok=True)
                    _walk(child_src, child_dst)
                elif entry.is_file(follow_symlinks=False):
                    file_pairs.append((child_src, child_dst))

    _walk(src_root, dst_root)

    def _copy_pair(pair: tuple[Path, Path], abort_event: threading.Event) -> None:
        check_cancellation(cancellation_event)
        if abort_event.is_set():
            raise InterruptedError("Concurrent directory copy aborted.")
        shutil.copy2(pair[0], pair[1])

    run_concurrent_tasks(
        file_pairs,
        _copy_pair,
        max_workers=max_workers,
        cancellation_event=cancellation_event,
        thread_name_prefix="bsm-copy-tree",
    )


# A fixed lock pool bounds memory while serializing operations on the same path.
_replacement_locks = tuple(threading.Lock() for _ in range(64))
_WINDOWS_SHARING_WINERRORS = {5, 32, 33}


def _path_lock(path: str) -> threading.Lock:
    key = os.path.normcase(os.path.realpath(path))
    return _replacement_locks[hash(key) % len(_replacement_locks)]


def replace_file(source: str, target: str) -> None:
    """Serialize local writers and retry brief external Windows sharing conflicts."""
    with _path_lock(target):
        for attempt in range(8):
            try:
                os.replace(source, target)
                return
            except PermissionError as error:
                if (
                    getattr(error, "winerror", None) not in _WINDOWS_SHARING_WINERRORS
                    or attempt == 7
                ):
                    raise
                time.sleep(min(0.005 * 2**attempt, 0.1))


_replace_file = replace_file


def remove_file(path: str, *, missing_ok: bool = True) -> None:
    """Serialize local removals and retry brief external Windows sharing conflicts."""
    with _path_lock(path):
        for attempt in range(8):
            try:
                os.remove(path)
                return
            except FileNotFoundError:
                if missing_ok:
                    return
                raise
            except PermissionError as error:
                if (
                    getattr(error, "winerror", None) not in _WINDOWS_SHARING_WINERRORS
                    or attempt == 7
                ):
                    raise
                time.sleep(min(0.005 * 2**attempt, 0.1))


def read_text_file(path: str, *, encoding: str = "utf-8") -> str:
    """Serialize local reads and retry brief external Windows sharing conflicts."""
    with _path_lock(path):
        for attempt in range(8):
            try:
                with open(path, encoding=encoding) as file:
                    return file.read()
            except PermissionError as error:
                if (
                    getattr(error, "winerror", None) not in _WINDOWS_SHARING_WINERRORS
                    or attempt == 7
                ):
                    raise
                time.sleep(min(0.005 * 2**attempt, 0.1))
        raise AssertionError("unreachable")


def _sync_atomic_json_dump(data: Any, filepath: str, indent: int = 4) -> None:
    """
    Executes synchronously within a worker thread. Writes data to a
    temporary file and performs an atomic swap to prevent corruption.
    """
    # Append a unique ID to prevent temp file collision during heavy concurrency
    temp_filepath = f"{filepath}.{uuid.uuid4().hex}.tmp"
    try:
        # Guarantee directory existence
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)

        with open(temp_filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())  # Force OS buffer write to physical media

        _replace_file(temp_filepath, filepath)
    except BaseException:
        if os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except OSError:
                pass
        raise


def _sync_json_load(filepath: str) -> Any:
    """Executes synchronously within a worker thread to safely parse JSON files."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Target JSON file not found: {filepath}")
    return json.loads(read_text_file(filepath))


async def save_json(data: Any, filepath: str, indent: int = 4) -> None:
    """Non-blocking asynchronous entry point to save data to a JSON file safely."""
    await run_in_thread(_sync_atomic_json_dump, data, filepath, indent)


async def load_json(filepath: str) -> Any:
    """Non-blocking asynchronous entry point to read and parse a JSON file safely."""
    return await run_in_thread(_sync_json_load, filepath)


def _sync_atomic_lines_dump(lines: List[str], filepath: str) -> None:
    """
    Executes synchronously within a worker thread. Writes lines of text to a
    temporary file and performs an atomic swap to prevent corruption.
    """
    temp_filepath = f"{filepath}.{uuid.uuid4().hex}.tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)

        with open(temp_filepath, "w", encoding="utf-8") as f:
            f.writelines(lines)
            f.flush()
            os.fsync(f.fileno())

        _replace_file(temp_filepath, filepath)
    except BaseException:
        if os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except OSError:
                pass
        raise


def _sync_lines_load(filepath: str) -> List[str]:
    """Executes synchronously within a worker thread to safely read lines from a file."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Target file not found: {filepath}")
    return read_text_file(filepath).splitlines(keepends=True)


async def save_lines(lines: List[str], filepath: str) -> None:
    """Non-blocking asynchronous entry point to save lines of text to a file safely."""
    await run_in_thread(_sync_atomic_lines_dump, lines, filepath)


async def load_lines(filepath: str) -> List[str]:
    """Non-blocking asynchronous entry point to read lines from a file safely."""
    return await run_in_thread(_sync_lines_load, filepath)


@asynccontextmanager
async def temporary_directory(
    parent: str | Path | None = None, *, prefix: str = "bsm-"
) -> AsyncIterator[Path]:
    """Cancellation-owned temporary directories without event-loop filesystem work."""
    directory: Path | None = None
    original: BaseException | None = None

    def create() -> None:
        nonlocal directory
        directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))

    try:
        await run_in_thread(create)
        assert directory is not None
        yield directory
    except BaseException as error:
        original = error
        raise
    finally:
        if directory is not None:
            started = time.monotonic()
            status = "failed"
            try:

                def _rmtree_readonly() -> None:
                    def _handle_readonly(func: Any, path: str, _exc: Any) -> None:
                        os.chmod(path, 0o700)
                        func(path)

                    try:
                        shutil.rmtree(directory)
                    except PermissionError:
                        shutil.rmtree(directory, onerror=_handle_readonly)

                await run_in_thread(_rmtree_readonly)
                status = "completed"
            except BaseException as cleanup_error:
                if original is None:
                    raise
                original.add_note(
                    f"Temporary directory cleanup also failed: {type(cleanup_error).__name__}"
                )
            finally:
                logging.getLogger(__name__).debug(
                    "Temporary staging cleanup: status=%s duration_ms=%.3f",
                    status,
                    (time.monotonic() - started) * 1000,
                )
