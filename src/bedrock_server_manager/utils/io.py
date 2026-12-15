import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, List

from .threads import run_in_thread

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
    except Exception as e:
        if os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except OSError:
                pass
        raise e


def _sync_json_load(filepath: str) -> Any:
    """Executes synchronously within a worker thread to safely parse JSON files."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Target JSON file not found: {filepath}")
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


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
    except Exception as e:
        if os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except OSError:
                pass
        raise e


def _sync_lines_load(filepath: str) -> List[str]:
    """Executes synchronously within a worker thread to safely read lines from a file."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Target file not found: {filepath}")
    with open(filepath, "r", encoding="utf-8") as f:
        return f.readlines()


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
                await run_in_thread(shutil.rmtree, directory)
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
