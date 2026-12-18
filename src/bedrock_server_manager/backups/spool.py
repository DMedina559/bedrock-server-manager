"""Private, capture-local sequential copies of staged file contents."""

from pathlib import Path
from typing import BinaryIO

from ..utils.threads import run_in_thread


class CaptureSpool:
    """Keep one open file during sequential capture; never persist its index."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: dict[Path, tuple[int, int, int]] = {}
        self.stream: BinaryIO | None = None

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
        if self.stream is None:
            raise RuntimeError("Backup spool stream is not open.")
        self.stream.flush()

    def offset(self, source: Path, expected_size: int | None = None) -> int | None:
        entry = self.entries.get(source)
        if entry is None:
            return None
        size, modified, offset = entry
        if expected_size is not None and expected_size == size:
            return offset
        metadata = source.stat()
        return (
            offset
            if (metadata.st_size, metadata.st_mtime_ns) == (size, modified)
            else None
        )
