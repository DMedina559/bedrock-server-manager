"""Standalone tests for filesystem.storage disk usage and directory sizing."""

from pathlib import Path

from bedrock_server_manager.filesystem.storage import (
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
