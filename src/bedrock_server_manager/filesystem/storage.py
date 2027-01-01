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
    """Thread-safe bounded TTL cache for filesystem storage calculations.

    Supports generation- and per-key-revision-checked writes so concurrent
    invalidations or explicit refreshes never get overwritten by an older
    in-flight computation, as well as single-flight deduplication for
    simultaneous misses on the same key.
    """

    def __init__(self, ttl_seconds: float = 60.0, max_entries: int = 128) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, Any, int]] = {}
        self._generation: int = 0
        self._next_seq: int = 0
        self._key_seq: dict[str, int] = {}
        self._inflight: dict[str, tuple[int, int, threading.Event]] = {}

    @property
    def generation(self) -> int:
        """Current invalidation generation counter."""
        with self._lock:
            return self._generation

    def begin_compute(self, key: str) -> tuple[int, int]:
        """Reserve a globally monotonic ``(generation, compute_seq)`` token for ``key``."""
        with self._lock:
            self._next_seq += 1
            seq = self._next_seq
            self._key_seq[key] = seq
            self._prune_key_seq_locked()
            return self._generation, seq

    def _prune_key_seq_locked(self) -> None:
        max_seq_keys = max(self._max_entries * 2, 16)
        if len(self._key_seq) <= max_seq_keys:
            return
        for key in list(self._key_seq):
            if key not in self._entries and key not in self._inflight:
                self._key_seq.pop(key, None)
                if len(self._key_seq) <= max_seq_keys:
                    break

    def _evict_expired_locked(self, now: float) -> None:
        expired = [
            key for key, (ts, _, _) in self._entries.items() if (now - ts) >= self._ttl
        ]
        for key in expired:
            self._entries.pop(key, None)
            if key not in self._inflight:
                self._key_seq.pop(key, None)

    def _enforce_capacity_locked(self) -> None:
        while len(self._entries) > self._max_entries:
            oldest_key = min(self._entries.items(), key=lambda item: item[1][0])[0]
            self._entries.pop(oldest_key, None)
            if oldest_key not in self._inflight:
                self._key_seq.pop(oldest_key, None)

    def get(self, key: str) -> tuple[bool, Any]:
        """Return ``(hit, value)`` for ``key`` if present and unexpired."""
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False, None
            if (now - entry[0]) >= self._ttl:
                self._entries.pop(key, None)
                return False, None
            return True, entry[1]

    def set(
        self,
        key: str,
        value: Any,
        *,
        expected_generation: int | None = None,
        compute_seq: int | None = None,
    ) -> bool:
        """Store ``value`` under ``key`` unless superseded by invalidation or a newer compute."""
        now = time.monotonic()
        with self._lock:
            if (
                expected_generation is not None
                and self._generation != expected_generation
            ):
                return False
            if compute_seq is not None:
                latest_seq = self._key_seq.get(key)
                if latest_seq is None or compute_seq != latest_seq:
                    return False
                existing = self._entries.get(key)
                if existing is not None and compute_seq < existing[2]:
                    return False
                effective_seq = compute_seq
            else:
                self._next_seq += 1
                effective_seq = self._next_seq
                self._key_seq[key] = effective_seq
            self._evict_expired_locked(now)
            self._entries[key] = (now, value, effective_seq)
            self._enforce_capacity_locked()
            return True

    def get_or_compute(
        self,
        key: str,
        compute: Callable[[], T],
        *,
        refresh: bool = False,
    ) -> tuple[T, bool]:
        """Return ``(value, was_cached)`` using cached data when fresh."""
        while True:
            now = time.monotonic()
            wait_event: threading.Event | None = None
            with self._lock:
                if not refresh:
                    entry = self._entries.get(key)
                    if entry is not None:
                        if (now - entry[0]) < self._ttl:
                            return entry[1], True
                        self._entries.pop(key, None)
                    existing_inflight = self._inflight.get(key)
                    if (
                        existing_inflight is not None
                        and existing_inflight[0] == self._generation
                    ):
                        wait_event = existing_inflight[2]
                    else:
                        my_event = threading.Event()
                        gen = self._generation
                        self._next_seq += 1
                        seq = self._next_seq
                        self._key_seq[key] = seq
                        self._inflight[key] = (gen, seq, my_event)
                else:
                    my_event = threading.Event()
                    gen = self._generation
                    self._next_seq += 1
                    seq = self._next_seq
                    self._key_seq[key] = seq
                    self._inflight[key] = (gen, seq, my_event)

            if wait_event is not None:
                wait_event.wait()
                continue

            try:
                value = compute()
            except BaseException:
                with self._lock:
                    current = self._inflight.get(key)
                    if current is not None and current[2] is my_event:
                        self._inflight.pop(key, None)
                    if self._key_seq.get(key) == seq and key not in self._entries:
                        self._key_seq.pop(key, None)
                    self._prune_key_seq_locked()
                    my_event.set()
                raise

            now = time.monotonic()
            with self._lock:
                if self._generation == gen and self._key_seq.get(key) == seq:
                    self._evict_expired_locked(now)
                    self._entries[key] = (now, value, seq)
                    self._enforce_capacity_locked()
                current = self._inflight.get(key)
                if current is not None and current[2] is my_event:
                    self._inflight.pop(key, None)
                my_event.set()
            return value, False

    def invalidate(self, key: str | None = None) -> None:
        """Invalidate a single cache key or clear all cached storage entries."""
        with self._lock:
            self._generation += 1
            if key is None:
                self._entries.clear()
                self._key_seq.clear()
            else:
                self._entries.pop(key, None)
                self._key_seq.pop(key, None)

    def invalidate_prefix(self, prefix: str) -> None:
        """Invalidate all cache keys starting with ``prefix``."""
        with self._lock:
            self._generation += 1
            matching = [k for k in self._entries if k.startswith(prefix)]
            for key in matching:
                self._entries.pop(key, None)
            matching_seq = [k for k in self._key_seq if k.startswith(prefix)]
            for key in matching_seq:
                self._key_seq.pop(key, None)


__all__ = [
    "StorageTTLCache",
    "dir_size_bytes",
    "disk_usage_for_paths",
    "existing_anchor",
    "list_file_sizes",
]
