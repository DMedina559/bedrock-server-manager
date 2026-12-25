"""Safe log file inventory and path resolution for application and server logs."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Literal

from ..logging import get_application_log_path
from ..utils.server import core_validate_server_name_format

_ROTATED_SUFFIX_RE = re.compile(r"\.log\.\d+$")


@dataclass(frozen=True)
class LogFileMeta:
    """Metadata describing one discoverable log file on disk."""

    filename: str
    path: Path
    scope: Literal["app", "server"]
    server_name: str | None
    size_bytes: int
    modified_at: str
    mtime: float
    is_active: bool
    is_rotated: bool


def is_rotated_log_filename(filename: str) -> bool:
    """Return ``True`` when ``filename`` is a numeric rotation suffix (``.log.N``)."""
    return bool(_ROTATED_SUFFIX_RE.search(filename))


def is_valid_log_filename(filename: str) -> bool:
    """Validate that ``filename`` is a safe single-segment ``.log`` or ``.log.N`` name."""
    if not filename or len(filename) > 255:
        return False
    if "/" in filename or "\\" in filename or "\x00" in filename:
        return False
    if filename in {".", ".."} or filename.startswith("."):
        return False
    return filename.endswith(".log") or is_rotated_log_filename(filename)


def _norm_realpath(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _format_utc_iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")


def _scan_log_directory(
    directory: Path,
    *,
    scope: Literal["app", "server"],
    server_name: str | None,
    active_real: str | None,
    excluded_reals: set[str],
) -> list[LogFileMeta]:
    if not directory.is_dir():
        return []
    base_real = _norm_realpath(directory)
    items: list[LogFileMeta] = []
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []

    for entry in entries:
        name = entry.name
        if not is_valid_log_filename(name):
            continue
        try:
            if not entry.is_file():
                continue
            target_real = _norm_realpath(entry)
            if (
                os.path.commonpath([base_real, target_real]) != base_real
                or target_real == base_real
            ):
                continue
            if target_real in excluded_reals:
                continue
            stat = entry.stat()
        except OSError:
            continue

        items.append(
            LogFileMeta(
                filename=name,
                path=entry,
                scope=scope,
                server_name=server_name,
                size_bytes=stat.st_size,
                modified_at=_format_utc_iso(stat.st_mtime),
                mtime=stat.st_mtime,
                is_active=active_real is not None and target_real == active_real,
                is_rotated=is_rotated_log_filename(name),
            )
        )

    items.sort(
        key=lambda item: (item.is_active, item.mtime, item.filename), reverse=True
    )
    return items


def list_app_log_files(
    log_dir: str | Path,
    *,
    active_path: str | Path | None = None,
    exclude_paths: Iterable[str | Path] = (),
) -> list[LogFileMeta]:
    """List application log files in ``log_dir`` ordered newest first.

    If ``active_path`` is omitted, the process's own active BSM file handler
    path in ``log_dir`` is used when present.
    """
    directory = Path(log_dir)
    resolved_active = (
        active_path
        if active_path is not None
        else get_application_log_path(str(directory))
    )
    active_real = _norm_realpath(resolved_active) if resolved_active else None
    excluded = {_norm_realpath(p) for p in exclude_paths}
    return _scan_log_directory(
        directory,
        scope="app",
        server_name=None,
        active_real=active_real,
        excluded_reals=excluded,
    )


def list_server_log_files(
    log_dir: str | Path,
    server_name: str,
    *,
    active_path: str | Path | None = None,
) -> list[LogFileMeta]:
    """List log files for ``server_name`` under ``<log_dir>/servers/<server_name>``."""
    core_validate_server_name_format(server_name)
    directory = Path(log_dir) / "servers" / server_name
    active_real = _norm_realpath(active_path) if active_path else None
    return _scan_log_directory(
        directory,
        scope="server",
        server_name=server_name,
        active_real=active_real,
        excluded_reals=set(),
    )


def resolve_log_file(
    log_dir: str | Path,
    scope: Literal["app", "server"],
    filename: str,
    *,
    server_name: str | None = None,
) -> Path:
    """Resolve and validate a single log file inside the authorized log directory.

    Rejects path traversal, non-log filenames, and symlinks resolving outside
    the target log directory.

    :raises ValueError: When ``filename`` or ``server_name`` is invalid or escapes ``log_dir``.
    :raises FileNotFoundError: When the requested log file does not exist.
    """
    if not is_valid_log_filename(filename):
        raise ValueError("Invalid log filename.")

    root = Path(log_dir)
    if scope == "app":
        base_dir = root
    elif scope == "server":
        if not server_name:
            raise ValueError("Server name is required for server logs.")
        core_validate_server_name_format(server_name)
        base_dir = root / "servers" / server_name
    else:
        raise ValueError("Invalid log scope.")

    if not base_dir.is_dir():
        raise FileNotFoundError("Log file not found.")

    candidate = base_dir / filename
    if not candidate.exists() or not candidate.is_file():
        raise FileNotFoundError("Log file not found.")

    base_real = _norm_realpath(base_dir)
    target_real = _norm_realpath(candidate)
    try:
        common = os.path.commonpath([base_real, target_real])
    except ValueError as error:
        raise ValueError("Log path escapes the configured log directory.") from error
    if common != base_real or target_real == base_real:
        raise ValueError("Log path escapes the configured log directory.")

    return Path(target_real)
