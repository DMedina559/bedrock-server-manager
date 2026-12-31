"""Cross-platform filesystem, symlink, permission, and I/O fault-injection tests."""

from __future__ import annotations

import errno
import io
import os
import zipfile
from pathlib import Path

import pytest
from bsm_test_utils.faults import (
    DiskFullFault,
    PermissionTracker,
    TransientIOFault,
    create_corrupt_zip,
    create_symlink_tree,
)

from bedrock_server_manager.error import FileOperationError, InvalidServerNameError
from bedrock_server_manager.filesystem.operations import (
    atomic_stream_file,
    extract_archive,
    file_transaction,
    resolve_contained_path,
    validate_archive,
)


def test_resolve_contained_path_rejects_symlink_escape(tmp_path: Path) -> None:
    """Symlinks pointing outside the containment root must be rejected."""
    sandbox = tmp_path / "sandbox"
    try:
        link_path, _outside = create_symlink_tree(sandbox, link_name="escape_link")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink privilege not available")
        raise

    with pytest.raises((FileOperationError, InvalidServerNameError, ValueError)):
        resolve_contained_path(sandbox, link_path.name)


def test_atomic_stream_file_rolls_back_on_enospc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ENOSPC mid-stream must leave any existing target untouched and remove temp files."""
    target = tmp_path / "config.json"
    target.write_text('{"original": true}', encoding="utf-8")

    fault = DiskFullFault(allow_calls=0)

    class _FailingStream(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            fault.trigger()
            return super().read(size)

    with pytest.raises(OSError) as exc_info:
        atomic_stream_file(_FailingStream(b'{"corrupt": true}'), target)
    assert exc_info.value.errno == errno.ENOSPC
    assert target.read_text(encoding="utf-8") == '{"original": true}'
    leftovers = [p for p in tmp_path.iterdir() if p.name != "config.json"]
    assert leftovers == []


def test_validate_and_extract_archive_rejects_corrupt_and_traversal_zips(
    tmp_path: Path,
) -> None:
    """Archive validation/extraction must reject truncated and traversal ZIPs."""
    truncated = create_corrupt_zip(tmp_path / "truncated.zip", mode="truncated")
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(truncated, "r")

    traversal = create_corrupt_zip(tmp_path / "traversal.zip", mode="traversal")
    dest = tmp_path / "out"
    with zipfile.ZipFile(traversal, "r") as zf:
        with pytest.raises(zipfile.BadZipFile):
            validate_archive(zf)
        with pytest.raises(zipfile.BadZipFile):
            extract_archive(zf, dest)
    assert not (tmp_path / "escape.txt").exists()


async def test_file_transaction_rolls_back_on_transient_io_failure(
    tmp_path: Path,
) -> None:
    """Injected I/O error inside a file_transaction rolls back staged writes cleanly."""
    target = tmp_path / "state.txt"
    target.write_text("before", encoding="utf-8")
    staged = tmp_path / "state.new"
    staged.write_text("after", encoding="utf-8")
    fault = TransientIOFault(fail_times=1, err_no=errno.EIO)

    with pytest.raises(OSError) as exc_info:
        async with file_transaction(tmp_path) as txn:
            txn.replace(staged, target)
            fault.check()

    assert exc_info.value.errno == errno.EIO
    assert target.read_text(encoding="utf-8") == "before"


def test_permission_tracker_cross_platform_readonly_teardown(
    tmp_path: Path,
    permission_tracker: PermissionTracker,
) -> None:
    """Read-only files created during fault tests are restored automatically on teardown."""
    protected = tmp_path / "protected.bin"
    protected.write_bytes(b"immutable")
    permission_tracker.make_readonly(protected)
    if os.name == "posix" and os.geteuid() != 0:
        assert not os.access(protected, os.W_OK)
    permission_tracker.restore_all()
    protected.write_bytes(b"restored")
    assert protected.read_bytes() == b"restored"
