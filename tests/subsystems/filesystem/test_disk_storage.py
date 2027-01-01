"""Standalone tests for filesystem.storage disk usage, directory sizing, and TTL cache."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from bedrock_server_manager.filesystem.storage import (
    StorageTTLCache,
    dir_size_bytes,
    disk_usage_for_paths,
)


def test_dir_size_bytes_skips_symlinks_and_missing(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    (root / "sub").mkdir(parents=True)
    (root / "a.bin").write_bytes(b"a" * 100)
    (root / "sub" / "b.bin").write_bytes(b"b" * 250)

    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x" * 1000)
    try:
        (root / "link.bin").symlink_to(outside)
    except OSError:
        pass

    assert dir_size_bytes(root) == 350
    assert dir_size_bytes(tmp_path / "missing") == 0


def test_disk_usage_for_paths_deduplicates_same_volume(tmp_path: Path) -> None:
    a = tmp_path / "servers"
    b = tmp_path / "backups"
    a.mkdir()
    disks = disk_usage_for_paths([("servers", a), ("backups", b)])
    assert len(disks) == 1
    assert disks[0]["label"] == "servers, backups"
    assert disks[0]["total_bytes"] > 0
    assert disks[0]["free_bytes"] >= 0
    assert 0.0 <= disks[0]["used_percent"] <= 100.0


def test_storage_ttl_cache_bounds_prefix_and_generation() -> None:
    cache = StorageTTLCache(ttl_seconds=60.0, max_entries=2)
    assert cache.set("server:alpha:1", "v1") is True
    assert cache.set("server:beta:1", "v2") is True
    assert cache.set("app:root", "v3") is True

    # Oldest entry evicted to enforce max_entries=2
    assert cache.get("server:alpha:1") == (False, None)
    assert cache.get("server:beta:1") == (True, "v2")
    assert cache.get("app:root") == (True, "v3")

    # Prefix invalidation clears matching keys only
    cache.invalidate_prefix("server:beta:")
    assert cache.get("server:beta:1") == (False, None)
    assert cache.get("app:root") == (True, "v3")

    # Generation-checked set rejects stale writes after invalidation
    gen = cache.generation
    cache.invalidate(None)
    assert cache.set("app:root", "stale", expected_generation=gen) is False
    assert cache.get("app:root") == (False, None)


def test_storage_ttl_cache_single_flight_and_error_non_poisoning() -> None:
    cache = StorageTTLCache(ttl_seconds=60.0)
    calls = 0
    started = threading.Event()
    release = threading.Event()

    def slow_compute() -> str:
        nonlocal calls
        calls += 1
        started.set()
        release.wait(timeout=5.0)
        return "computed"

    results: list[tuple[str, bool]] = []

    def worker() -> None:
        results.append(cache.get_or_compute("shared", slow_compute))

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    assert started.wait(timeout=5.0)
    t2.start()
    time.sleep(0.05)
    release.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert calls == 1
    assert len(results) == 2
    assert {val for val, _ in results} == {"computed"}

    # Failure must not poison the cache
    with pytest.raises(RuntimeError, match="boom"):
        cache.get_or_compute(
            "failing", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        )
    assert cache.get("failing") == (False, None)


def test_storage_ttl_cache_rejects_older_compute_seq_after_newer_refresh() -> None:
    cache = StorageTTLCache(ttl_seconds=60.0)
    gen_a, seq_a = cache.begin_compute("app:root")
    gen_b, seq_b = cache.begin_compute("app:root")
    assert seq_b > seq_a

    # Newer compute finishes first and populates cache
    assert (
        cache.set("app:root", "newer", expected_generation=gen_b, compute_seq=seq_b)
        is True
    )
    # Older compute finishes later and must not overwrite newer snapshot
    assert (
        cache.set("app:root", "older", expected_generation=gen_a, compute_seq=seq_a)
        is False
    )
    assert cache.get("app:root") == (True, "newer")

    # Sequence metadata is cleaned up on eviction and invalidation, and
    # evicted tokens can no longer write stale results back into the cache.
    small = StorageTTLCache(ttl_seconds=60.0, max_entries=2)
    gen_old, seq_old = small.begin_compute("app:root")
    gen_new, seq_new = small.begin_compute("app:root")
    assert (
        small.set("app:root", "newer", expected_generation=gen_new, compute_seq=seq_new)
        is True
    )
    for i in range(10):
        small.set(f"server:s{i}:dir", i)
    assert len(small._key_seq) <= 2
    assert (
        small.set("app:root", "stale", expected_generation=gen_old, compute_seq=seq_old)
        is False
    )
    assert small.get("app:root") == (False, None)
    small.invalidate_prefix("server:")
    assert small._key_seq == {}
