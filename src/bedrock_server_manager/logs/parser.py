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

# Bedrock Dedicated Server log lines:
#   [2026-12-24 18:44:20:289 INFO] Starting Server
#   [2026-12-24 18:44:20.289 WARN] [Scripting] Something happened
#   [INFO] Player Alex joined
_BDS_TIMESTAMPED_LINE_RE = re.compile(
    r"^\[(?P<date>\d{4}-\d{2}-\d{2})[ T](?P<time>\d{2}:\d{2}:\d{2})(?:[:.,](?P<ms>\d{1,6}))?"
    r"\s+(?P<level>VERBOSE|TRACE|DEBUG|INFO|LOG|WARN|WARNING|ERROR|ERR|FATAL|CRITICAL)\]"
    r"\s*(?P<message>.*)$",
    re.IGNORECASE,
)
_BDS_SHORT_LINE_RE = re.compile(
    r"^\[(?P<level>VERBOSE|TRACE|DEBUG|INFO|LOG|WARN|WARNING|ERROR|ERR|FATAL|CRITICAL)\]"
    r"\s*(?P<message>.*)$",
    re.IGNORECASE,
)
_BDS_CATEGORY_RE = re.compile(
    r"^\[(?P<category>[A-Za-z0-9_.\- /]{1,48})\]\s*(?P<rest>.*)$"
)
_BDS_LEVEL_MAP: dict[str, str] = {
    "VERBOSE": "DEBUG",
    "TRACE": "DEBUG",
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "LOG": "INFO",
    "WARN": "WARNING",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "FATAL": "CRITICAL",
    "CRITICAL": "CRITICAL",
}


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


def _infer_bds_category(message: str) -> tuple[str, str]:
    """Extract an optional ``[Category]`` tag or infer a concise BDS log category."""
    cat_match = _BDS_CATEGORY_RE.match(message)
    if cat_match:
        category = cat_match.group("category").strip()
        rest = cat_match.group("rest")
        if category:
            return category, rest
    lower = message.lower()
    if lower.startswith("pack stack"):
        return "packs", message
    if lower.startswith(
        ("player connected:", "player disconnected:", "player spawned:")
    ):
        return "players", message
    return "server", message


def parse_server_log_text(
    text: str, *, server_name: str | None = None
) -> list[ParsedLogEntry]:
    """Parse Bedrock Dedicated Server ``.log`` output into structured entries.

    Handles standard ``[YYYY-MM-DD HH:MM:SS:mmm LEVEL]`` lines, short
    ``[LEVEL]`` lines, optional ``[Category]`` prefixes, multiline continuations,
    and standalone lifecycle lines (such as ``NO LOG FILE!`` and ``Quit correctly``).
    """
    entries: list[ParsedLogEntry] = []
    lines = text.replace("\r\n", "\n").splitlines()

    for idx, line in enumerate(lines):
        line_no = idx + 1
        ts_match = _BDS_TIMESTAMPED_LINE_RE.match(line)
        if ts_match:
            date_part = ts_match.group("date")
            time_part = ts_match.group("time")
            ms_part = ts_match.group("ms")
            ts_str = (
                f"{date_part}T{time_part}.{ms_part}"
                if ms_part
                else f"{date_part}T{time_part}"
            )
            level = _BDS_LEVEL_MAP.get(ts_match.group("level").upper(), "INFO")
            raw_msg = ts_match.group("message").strip()
            logger_name, msg = (
                _infer_bds_category(raw_msg) if raw_msg else ("server", "")
            )
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=ts_str,
                    level=level,
                    logger=logger_name,
                    server_name=server_name,
                    message=msg,
                    traceback=None,
                    _parsed_ts=_parse_iso_timestamp(ts_str),
                )
            )
            continue

        short_match = _BDS_SHORT_LINE_RE.match(line)
        if short_match:
            level = _BDS_LEVEL_MAP.get(short_match.group("level").upper(), "INFO")
            raw_msg = short_match.group("message").strip()
            logger_name, msg = (
                _infer_bds_category(raw_msg) if raw_msg else ("server", "")
            )
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=None,
                    level=level,
                    logger=logger_name,
                    server_name=server_name,
                    message=msg,
                    traceback=None,
                    _parsed_ts=None,
                )
            )
            continue

        stripped = line.strip()
        if not stripped:
            continue

        # Standalone BDS startup/shutdown messages without a bracketed header.
        if stripped.startswith("NO LOG FILE!") or stripped == "Quit correctly":
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=None,
                    level="INFO",
                    logger="server",
                    server_name=server_name,
                    message=stripped,
                    traceback=None,
                    _parsed_ts=None,
                )
            )
            continue

        if entries:
            prev = entries[-1]
            if not prev.message:
                logger_name, msg = _infer_bds_category(stripped)
                prev.logger = logger_name
                prev.message = msg
            else:
                prev.traceback = f"{prev.traceback}\n{line}" if prev.traceback else line
        else:
            entries.append(
                ParsedLogEntry(
                    line_number=line_no,
                    timestamp=None,
                    level="INFO",
                    logger="server",
                    server_name=server_name,
                    message=stripped,
                    traceback=None,
                    _parsed_ts=None,
                )
            )

    return entries


def _filter_and_paginate_entries(
    all_entries: list[ParsedLogEntry],
    *,
    file_id: str,
    truncated: bool,
    levels: Iterable[str] | None = None,
    logger_filter: str | None = None,
    entry_server: str | None = None,
    search: str | None = None,
    since: str | None = None,
    until: str | None = None,
    order: Literal["desc", "asc"] = "desc",
    offset: int = 0,
    limit: int = 200,
) -> StructuredLogResult:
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
        {
            _BDS_LEVEL_MAP.get(lvl.strip().upper(), lvl.strip().upper())
            for lvl in levels
            if lvl and lvl.strip()
        }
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
        file_id=file_id,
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


def _read_bounded_log_text(
    path: str | Path, max_scan_bytes: int
) -> tuple[str, str, bool]:
    if max_scan_bytes <= 0:
        raise ValueError("max_scan_bytes must be a positive integer.")
    with open(path, "rb") as file:
        stat = os.fstat(file.fileno())
        identity = compute_file_id(path, stat)
        truncated = stat.st_size > max_scan_bytes
        if truncated:
            file.seek(stat.st_size - max_scan_bytes)
            file.readline()
        raw_bytes = file.read(max_scan_bytes)
    return raw_bytes.decode("utf-8", errors="replace"), identity, truncated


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
    text, identity, truncated = _read_bounded_log_text(path, max_scan_bytes)
    all_entries = parse_application_log_text(text)
    return _filter_and_paginate_entries(
        all_entries,
        file_id=identity,
        truncated=truncated,
        levels=levels,
        logger_filter=logger_filter,
        entry_server=entry_server,
        search=search,
        since=since,
        until=until,
        order=order,
        offset=offset,
        limit=limit,
    )


def query_server_log(
    path: str | Path,
    *,
    server_name: str | None = None,
    levels: Iterable[str] | None = None,
    logger_filter: str | None = None,
    search: str | None = None,
    since: str | None = None,
    until: str | None = None,
    order: Literal["desc", "asc"] = "desc",
    offset: int = 0,
    limit: int = 200,
    max_scan_bytes: int = DEFAULT_MAX_SCAN_BYTES,
) -> StructuredLogResult:
    """Parse and filter a Bedrock server ``.log`` file with bounded memory usage."""
    text, identity, truncated = _read_bounded_log_text(path, max_scan_bytes)
    all_entries = parse_server_log_text(text, server_name=server_name)
    return _filter_and_paginate_entries(
        all_entries,
        file_id=identity,
        truncated=truncated,
        levels=levels,
        logger_filter=logger_filter,
        entry_server=None,
        search=search,
        since=since,
        until=until,
        order=order,
        offset=offset,
        limit=limit,
    )
