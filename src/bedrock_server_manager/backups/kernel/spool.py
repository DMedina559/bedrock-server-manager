"""Private, capture-local sequential copies of staged file contents."""

import hashlib
import threading
import time
from pathlib import Path
from typing import BinaryIO

from ...error import BackupRestoreError
from ...foundation.concurrency import check_cancellation, run_in_thread


class CaptureSpool:
    """Keep one open file during sequential capture; never persist its index."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: dict[Path, tuple[int, int | None, int]] = {}
        self.metadata: dict[Path, tuple[int, str, bool]] = {}
        self.directories: set[Path] = set()
        self.stream: BinaryIO | None = None
        self._lock = threading.Lock()

    def __enter__(self):
        self.stream = self.path.open("x+b")
        return self

    def __exit__(self, *args):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    async def __aenter__(self):
        try:
            return await run_in_thread(self.__enter__)
        except BaseException:
            self.__exit__(None, None, None)
            raise

    async def __aexit__(self, *args):
        try:
            await run_in_thread(self.__exit__, *args)
        finally:
            self.__exit__(*args)

    def flush(self) -> None:
        with self._lock:
            if self.stream is None:
                raise RuntimeError("Backup spool stream is not open.")
            self.stream.flush()

    def record_directory(self, target: Path) -> None:
        with self._lock:
            self.directories.add(target)

    def append_bytes(
        self,
        target: Path,
        data: bytes,
        *,
        sha256: str,
        executable: bool,
        mtime_ns: int | None = None,
    ) -> int:
        """Append a contiguous in-memory file payload to the spool."""
        with self._lock:
            if self.stream is None:
                raise RuntimeError("Backup spool stream is not open.")
            offset = self.stream.tell()
            if data:
                self.stream.write(data)
            size = len(data)
            self.entries[target] = (size, mtime_ns, offset)
            self.metadata[target] = (size, sha256, executable)
            return offset

    def append_stream(
        self,
        target: Path,
        source_stream: BinaryIO,
        *,
        initial_chunk: bytes = b"",
        size_limit: int | None = None,
        executable: bool = False,
        cancellation_event: threading.Event | None = None,
        abort_event: threading.Event | None = None,
        target_output: BinaryIO | None = None,
        timings: dict[str, float] | None = None,
    ) -> tuple[int, str, int]:
        """Stream a large file contiguously into the spool with bounded RAM."""
        hasher = hashlib.sha256()
        total = 0
        chunk_size = 1024 * 1024

        def _check_abort() -> None:
            check_cancellation(cancellation_event)
            if abort_event is not None and abort_event.is_set():
                raise InterruptedError("Backup capture aborted.")

        with self._lock:
            if self.stream is None:
                raise RuntimeError("Backup spool stream is not open.")
            stream = self.stream
            offset = stream.tell()

            def _emit(chunk: bytes) -> None:
                nonlocal total
                if not chunk:
                    return
                if target_output is not None:
                    started = time.perf_counter()
                    target_output.write(chunk)
                    if timings is not None:
                        timings["write"] = timings.get("write", 0.0) + (
                            time.perf_counter() - started
                        )
                started = time.perf_counter()
                hasher.update(chunk)
                stream.write(chunk)
                if timings is not None:
                    timings["hash_spool"] = timings.get("hash_spool", 0.0) + (
                        time.perf_counter() - started
                    )
                total += len(chunk)

            if initial_chunk:
                _check_abort()
                if size_limit is not None and len(initial_chunk) > size_limit:
                    _emit(initial_chunk[:size_limit])
                else:
                    _emit(initial_chunk)

            while True:
                _check_abort()
                if size_limit is not None:
                    remaining = size_limit - total
                    if remaining <= 0:
                        break
                    to_read = min(chunk_size, remaining)
                else:
                    to_read = chunk_size
                started = time.perf_counter()
                chunk = source_stream.read(to_read)
                if timings is not None:
                    timings["read"] = timings.get("read", 0.0) + (
                        time.perf_counter() - started
                    )
                if not chunk:
                    break
                _check_abort()
                _emit(chunk)

            if size_limit is not None and total < size_limit:
                raise BackupRestoreError(
                    "Live backup source is missing or shorter than reported."
                )

            digest_hex = hasher.hexdigest()
            self.entries[target] = (total, None, offset)
            self.metadata[target] = (total, digest_hex, executable)
            return total, digest_hex, offset

    def set_mtime(self, target: Path, mtime_ns: int | None) -> None:
        with self._lock:
            entry = self.entries.get(target)
            if entry is not None:
                self.entries[target] = (entry[0], mtime_ns, entry[2])

    def has_file(self, target: Path) -> bool:
        with self._lock:
            return target in self.metadata or target in self.entries

    def read_bytes(self, target: Path) -> bytes | None:
        """Read back a spooled file without disturbing the append cursor."""
        with self._lock:
            entry = self.entries.get(target)
            if entry is None:
                return None
            size, _, offset = entry
            if size == 0:
                return b""
            if self.stream is not None:
                pos = self.stream.tell()
                try:
                    self.stream.seek(offset)
                    return self.stream.read(size)
                finally:
                    self.stream.seek(pos)
        with self.path.open("rb") as reader:
            reader.seek(offset)
            return reader.read(size)

    def offset(self, source: Path, expected_size: int | None = None) -> int | None:
        with self._lock:
            entry = self.entries.get(source)
        if entry is None:
            return None
        size, modified, offset = entry
        if expected_size is not None and expected_size == size:
            return offset
        if modified is None:
            return offset if expected_size is None else None
        metadata = source.stat()
        return (
            offset
            if (metadata.st_size, metadata.st_mtime_ns) == (size, modified)
            else None
        )
