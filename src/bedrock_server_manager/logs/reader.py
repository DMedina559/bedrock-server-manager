"""Bounded byte-offset log reading and raw line search."""

from __future__ import annotations

import asyncio
import codecs
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import aiofiles

DEFAULT_PAGE_SIZE = 64 * 1024
DEFAULT_MAX_SCAN_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class BytePage:
    """One UTF-8-aligned slice of a log file."""

    data: str
    start: int
    end: int
    file_id: str
    has_more: bool


@dataclass(frozen=True)
class RawSearchMatch:
    """One matching line returned from a raw log text search."""

    line_number: int
    line: str


@dataclass(frozen=True)
class RawSearchResult:
    """Bounded raw line-search result for a log file."""

    file_id: str
    matches: list[RawSearchMatch]
    total_matched: int
    truncated: bool


def compute_file_id(file_path: str | Path, stat: os.stat_result) -> str:
    """Return a stable SHA-256 identity for an open file's real path and inode."""
    normalized = os.path.normcase(os.path.realpath(str(file_path)))
    identity = f"{normalized}:{stat.st_dev}:{stat.st_ino}"
    return hashlib.sha256(identity.encode()).hexdigest()


async def read_byte_page(
    path: str | Path,
    *,
    before: int | None = None,
    file_id: str | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> BytePage:
    """Read a bounded UTF-8 page backwards from ``before`` (or EOF).

    :raises FileNotFoundError: When ``path`` cannot be opened.
    :raises ValueError: When ``file_id`` or ``before`` no longer matches the file on disk.
    """
    if page_size <= 0:
        raise ValueError("page_size must be a positive integer.")
    async with aiofiles.open(path, "rb") as file:
        stat = await asyncio.to_thread(os.fstat, file.fileno())
        identity = await asyncio.to_thread(compute_file_id, path, stat)
        if file_id is not None and file_id != identity:
            raise ValueError("Log file changed; reload the viewer.")
        end = stat.st_size if before is None else before
        if end < 0 or end > stat.st_size:
            raise ValueError("Log file changed; reload the viewer.")
        start = max(0, end - page_size)
        await file.seek(start)
        content = await file.read(end - start)
        # Align the leading boundary to a UTF-8 codepoint start so concatenated
        # pages preserve the complete file including partial and blank lines.
        while content and start > 0 and content[0] & 0xC0 == 0x80:
            content = content[1:]
            start += 1
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(content)
        end -= len(decoder.getstate()[0])
        return BytePage(
            data=text,
            start=start,
            end=end,
            file_id=identity,
            has_more=start > 0,
        )


def search_raw_log_lines(
    path: str | Path,
    *,
    search: str,
    max_matches: int = 500,
    max_scan_bytes: int = DEFAULT_MAX_SCAN_BYTES,
) -> RawSearchResult:
    """Search a log file case-insensitively and return bounded matching lines."""
    if max_scan_bytes <= 0:
        raise ValueError("max_scan_bytes must be a positive integer.")
    needle = search.strip().lower()
    with open(path, "rb") as file:
        stat = os.fstat(file.fileno())
        identity = compute_file_id(path, stat)
        truncated = stat.st_size > max_scan_bytes
        if truncated:
            start_offset = stat.st_size - max_scan_bytes
            # Only discard the first line when seeking into the middle of a line.
            file.seek(start_offset - 1)
            prev_byte = file.read(1)
            if prev_byte != b"\n":
                file.readline()
        raw_bytes = file.read(max_scan_bytes)

    text = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
    matches: list[RawSearchMatch] = []
    total_matched = 0
    for idx, line in enumerate(text.splitlines(), start=1):
        if not needle or needle in line.lower():
            total_matched += 1
            if len(matches) < max_matches:
                matches.append(RawSearchMatch(line_number=idx, line=line))

    return RawSearchResult(
        file_id=identity,
        matches=matches,
        total_matched=total_matched,
        truncated=truncated,
    )
