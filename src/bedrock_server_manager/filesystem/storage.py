"""Pure filesystem storage size and disk-usage helpers with bounded TTL caching."""

from __future__ import annotations

import os
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")


def dir_size_bytes(path: Path) -> int:
    """Return total byte size of regular files under ``path`` without following symlinks.

    Missing or unreadable entries are skipped gracefully so concurrent server writes
    or deletions never abort a storage scan.
    """
    if not path.exists() or path.is_symlink():
        return 0
    if path.is_file():
        try:
            return path.stat(follow_symlinks=False).st_size
        except OSError:
            return 0

    total = 0
    stack: list[str] = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def list_file_sizes(
    paths: list[str],
) -> list[tuple[str, int, datetime | None]]:
    """Return ``(basename, size_bytes, modified_at)`` metadata for each existing file path."""
    items: list[tuple[str, int, datetime | None]] = []
    for raw_path in paths:
        path = Path(raw_path)
        try:
            if path.is_symlink() or not path.is_file():
                continue
            stat_result = path.stat(follow_symlinks=False)
            items.append(
                (
                    path.name,
                    max(0, int(stat_result.st_size)),
                    datetime.fromtimestamp(stat_result.st_mtime, tz=timezone.utc),
                )
            )
        except OSError:
            continue
    items.sort(key=lambda entry: entry[0].lower())
    return items


def existing_anchor(path: Path) -> Path | None:
    """Return ``path`` or its nearest existing ancestor directory, or ``None``."""
    candidate = path
    while True:
        try:
            if candidate.exists():
                return candidate
        except OSError:
            return None
        parent = candidate.parent
        if parent == candidate:
            return None
        candidate = parent


def disk_usage_for_paths(
    labeled_paths: list[tuple[str, Path]],
) -> list[dict[str, Any]]:
    """Return deduplicated filesystem disk usage entries grouped by volume (``st_dev``)."""
    by_device: dict[int, dict[str, Any]] = {}
    order: list[int] = []

    for label, path in labeled_paths:
        anchor = existing_anchor(path)
        if anchor is None:
            continue
        try:
            dev = anchor.stat().st_dev
            usage = shutil.disk_usage(anchor)
        except OSError:
            continue

        if dev in by_device:
            labels: list[str] = by_device[dev]["_labels"]
            if label not in labels:
                labels.append(label)
            continue

        total = max(0, int(usage.total))
        free = max(0, int(usage.free))
        used = max(0, int(usage.used))
        used_percent = (
            round(min(100.0, max(0.0, (used / total) * 100.0)), 1) if total > 0 else 0.0
        )
        by_device[dev] = {
            "_labels": [label],
            "total_bytes": total,
            "used_bytes": used,
            "free_bytes": free,
            "used_percent": used_percent,
        }
        order.append(dev)

    results: list[dict[str, Any]] = []
    for dev in order:
        entry = by_device[dev]
        labels = entry.pop("_labels")
        entry["label"] = ", ".join(labels)
        results.append(entry)
    return results


class StorageTTLCache:
    """Thread-safe bounded TTL cache for filesystem storage calculations."""

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, Any]] = {}

    def get_or_compute(
        self,
        key: str,
        compute: Callable[[], T],
        *,
        refresh: bool = False,
    ) -> tuple[T, bool]:
        """Return ``(value, was_cached)`` using cached data when fresh."""
        now = time.monotonic()
        if not refresh:
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None and (now - entry[0]) < self._ttl:
                    return entry[1], True

        value = compute()
        with self._lock:
            self._entries[key] = (time.monotonic(), value)
        return value, False

    def invalidate(self, key: str | None = None) -> None:
        """Invalidate a single cache key or clear all cached storage entries."""
        with self._lock:
            if key is None:
                self._entries.clear()
            else:
                self._entries.pop(key, None)


__all__ = [
    "StorageTTLCache",
    "dir_size_bytes",
    "disk_usage_for_paths",
    "existing_anchor",
    "list_file_sizes",
]
