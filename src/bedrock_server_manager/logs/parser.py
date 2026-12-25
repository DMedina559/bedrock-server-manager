"""Canonical parser and filter engine for BSM application ``.log`` files."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Literal

from .reader import DEFAULT_MAX_SCAN_BYTES, compute_file_id

KNOWN_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

_APP_LOG_LINE_RE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:\d{2})?)"
    r"\s+-\s+"
    r"(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL|NOTSET)"
    r"\s+-\s+"
    r"(?P<logger>.+?)"
    r"\s+-\s+"
    r"(?P<message>.*)$"
)
_SERVER_TAG_RE = re.compile(r"^(?P<name>.+?)\s+\[server=(?P<server>[^\]]+)\]$")
_SEPARATOR_RE = re.compile(r"^={20,}$")


@dataclass
class ParsedLogEntry:
    """One structured application log record (with optional multiline traceback)."""

    line_number: int
    timestamp: str | None
    level: str
    logger: str
    server_name: str | None
    message: str
    traceback: str | None = None
    _parsed_ts: datetime | None = None


@dataclass(frozen=True)
class StructuredLogResult:
    """Filtered, paginated application log query result with file-level facets."""

    file_id: str
    entries: list[ParsedLogEntry]
    total_entries: int
    total_matched: int
    offset: int
    limit: int
    has_more: bool
    truncated: bool
    level_counts: dict[str, int]
    loggers: list[str]
    servers: list[str]


def _parse_iso_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip().replace(",", ".")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_application_log_text(text: str) -> list[ParsedLogEntry]:
    """Parse ``ApplicationFormatter`` text into structured entries.

    Groups multiline tracebacks under their parent record and folds
    ``log_separator`` session banners into concise ``session`` entries rather
    than attaching them to the previous log record.
    """
    entries: list[ParsedLogEntry] = []
    lines = text.replace("\r\n", "\n").splitlines()
    idx = 0
    total = len(lines)

    while idx < total:
        line = lines[idx]
        line_no = idx + 1

        # Collapse `log_separator` session banners (=== ... ===) into one INFO record.
        if _SEPARATOR_RE.match(line):
            banner_lines: list[str] = []
            banner_ts: str | None = None
            end_idx = idx + 1
            while end_idx < total and not _SEPARATOR_RE.match(lines[end_idx]):
                content = lines[end_idx].strip()
                if content:
                    banner_lines.append(content)
                    if content.startswith("Timestamp:"):
                        banner_ts = content.split(":", 1)[1].strip() or None
                end_idx += 1
            if end_idx < total and _SEPARATOR_RE.match(lines[end_idx]):
                summary = (
                    " | ".join(banner_lines) if banner_lines else "Session started"
                )
                entries.append(
                    ParsedLogEntry(
                        line_number=line_no,
                        timestamp=banner_ts,
                        level="INFO",
                        logger="session",
                        server_name=None,
                        message=summary,
                        traceback=None,
                        _parsed_ts=_parse_iso_timestamp(banner_ts),
                    )
                )
                idx = end_idx + 1
                continue

        match = _APP_LOG_LINE_RE.match(line)
        if match:
            raw_logger = match.group("logger").strip()
            server_name: str | None = None
            tag_match = _SERVER_TAG_RE.match(raw_logger)
            if tag_match:
                raw_logger = tag_match.group("name").strip()
                server_name = tag_match.group("server").strip() or None
            ts_str = match.group("timestamp")
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=ts_str,
                    level=match.group("level"),
                    logger=raw_logger,
                    server_name=server_name,
                    message=match.group("message"),
                    traceback=None,
                    _parsed_ts=_parse_iso_timestamp(ts_str),
                )
            )
            idx += 1
            continue

        # Blank lines between banners or records are ignored unless inside a traceback.
        if not line.strip():
            idx += 1
            continue

        if entries and entries[-1].logger != "session":
            prev = entries[-1]
            prev.traceback = f"{prev.traceback}\n{line}" if prev.traceback else line
        else:
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=None,
                    level="INFO",
                    logger="raw",
                    server_name=None,
                    message=line,
                    traceback=None,
                    _parsed_ts=None,
                )
            )
        idx += 1

    return entries


def query_application_log(
    path: str | Path,
    *,
    levels: Iterable[str] | None = None,
    logger_filter: str | None = None,
    entry_server: str | None = None,
    search: str | None = None,
    since: str | None = None,
    until: str | None = None,
    order: Literal["desc", "asc"] = "desc",
    offset: int = 0,
    limit: int = 200,
    max_scan_bytes: int = DEFAULT_MAX_SCAN_BYTES,
) -> StructuredLogResult:
    """Parse and filter an application ``.log`` file with bounded memory usage."""
    with open(path, "rb") as file:
        stat = os.fstat(file.fileno())
        identity = compute_file_id(path, stat)
        truncated = stat.st_size > max_scan_bytes
        if truncated:
            file.seek(stat.st_size - max_scan_bytes)
            file.readline()
        raw_bytes = file.read()

    text = raw_bytes.decode("utf-8", errors="replace")
    all_entries = parse_application_log_text(text)

    level_counts: dict[str, int] = {lvl: 0 for lvl in KNOWN_LEVELS}
    loggers_set: set[str] = set()
    servers_set: set[str] = set()
    for entry in all_entries:
        level_counts[entry.level] = level_counts.get(entry.level, 0) + 1
        if entry.logger:
            loggers_set.add(entry.logger)
        if entry.server_name:
            servers_set.add(entry.server_name)

    allowed_levels = (
        {lvl.strip().upper() for lvl in levels if lvl and lvl.strip()}
        if levels is not None
        else None
    )
    if allowed_levels is not None and not allowed_levels:
        allowed_levels = None

    logger_needle = logger_filter.strip().lower() if logger_filter else None
    server_needle = entry_server.strip().lower() if entry_server else None
    search_needle = search.strip().lower() if search else None
    since_dt = _parse_iso_timestamp(since) if since else None
    until_dt = _parse_iso_timestamp(until) if until else None

    filtered: list[ParsedLogEntry] = []
    for entry in all_entries:
        if allowed_levels is not None and entry.level not in allowed_levels:
            continue
        if logger_needle and logger_needle not in entry.logger.lower():
            continue
        if server_needle:
            if not entry.server_name or entry.server_name.lower() != server_needle:
                continue
        if since_dt is not None:
            if entry._parsed_ts is None or entry._parsed_ts < since_dt:
                continue
        if until_dt is not None:
            if entry._parsed_ts is None or entry._parsed_ts > until_dt:
                continue
        if search_needle:
            haystack = f"{entry.logger} {entry.server_name or ''} {entry.message}"
            if entry.traceback:
                haystack = f"{haystack}\n{entry.traceback}"
            if search_needle not in haystack.lower():
                continue
        filtered.append(entry)

    if order == "desc":
        filtered.reverse()

    total_matched = len(filtered)
    page = filtered[offset : offset + limit]
    has_more = offset + len(page) < total_matched

    return StructuredLogResult(
        file_id=identity,
        entries=page,
        total_entries=len(all_entries),
        total_matched=total_matched,
        offset=offset,
        limit=limit,
        has_more=has_more,
        truncated=truncated,
        level_counts=level_counts,
        loggers=sorted(loggers_set),
        servers=sorted(servers_set),
    )
