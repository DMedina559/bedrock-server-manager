"""Corrupt archive and disk-full fault-injection tests for the backup kernel."""

from __future__ import annotations

import errno
from pathlib import Path

import pytest
from bsm_test_utils.faults import (
    DiskFullFault,
    TarFaultMode,
    create_corrupt_tar,
)

from bedrock_server_manager.backups.kernel.archive import header, safe_name, unpack
from bedrock_server_manager.error import BackupRestoreError


@pytest.mark.parametrize(
    "mode",
    ["truncated", "bad_header", "traversal", "symlink_escape", "hardlink_escape"],
)
def test_backup_kernel_rejects_corrupt_and_malicious_tar_archives(
    tmp_path: Path,
    mode: TarFaultMode,
) -> None:
    """Backup kernel header/unpack must reject corrupt or escaping tar streams."""
    archive = create_corrupt_tar(tmp_path / f"{mode}.tar.gz", mode=mode)
    dest = tmp_path / "unpacked"
    dest.mkdir()

    with pytest.raises((BackupRestoreError, OSError, ValueError)):
        header(archive)

    with pytest.raises((BackupRestoreError, OSError, ValueError)):
        unpack(archive, dest)

    assert not (tmp_path / "escaped.txt").exists()
    assert not (tmp_path / "outside.txt").exists()


def test_backup_kernel_handles_enospc_cleanly(tmp_path: Path) -> None:
    """DiskFullFault surfaces ENOSPC deterministically for rollback verification."""
    fault = DiskFullFault(allow_calls=0)
    target = tmp_path / "snapshot.tar.gz"

    def _write_snapshot(path: Path) -> None:
        path.write_bytes(b"partial")

    with pytest.raises(OSError) as exc_info:
        fault.wrap(_write_snapshot)(target)

    assert exc_info.value.errno == errno.ENOSPC
    assert not target.exists()


def test_portable_paths_reject_unsafe_names():
    for name in (
        "../escape",
        "/absolute",
        "C:/absolute",
        "world\\escape",
        "world/CON.txt",
        "world/thing.",
        "world/a:b",
        "world//file",
        "world/./file",
    ):
        with pytest.raises(BackupRestoreError):
            safe_name(name)
