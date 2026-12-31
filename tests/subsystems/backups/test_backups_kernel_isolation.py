"""Standalone isolation tests for backups kernel modules (no AppContext or DB)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import TypeAdapter

from bedrock_server_manager.backups.kernel.contents import (
    DEFAULT_COMPONENTS,
    BackupComponents,
    BackupMode,
)
from bedrock_server_manager.backups.kernel.models import Component
from bedrock_server_manager.backups.kernel.spool import CaptureSpool


def test_backup_components_and_models_validate_independently() -> None:
    adapter = TypeAdapter(BackupComponents)
    components = adapter.validate_python(["world", "server.properties"])
    assert components == ["world", "server.properties"]
    assert "world" in DEFAULT_COMPONENTS
    assert TypeAdapter(BackupMode).validate_python("full") == "full"
    assert TypeAdapter(Component).validate_python("world") == "world"


async def test_capture_spool_records_bytes_independently(tmp_path: Path) -> None:
    spool_file = tmp_path / "capture.spool"
    payload = b"hello-bedrock"
    async with CaptureSpool(spool_file) as spool:
        target = Path("worlds/level.dat")
        spool.append_bytes(
            target,
            payload,
            sha256=hashlib.sha256(payload).hexdigest(),
            executable=False,
        )
        spool.flush()
        assert target in spool.entries
    assert spool_file.exists()


def test_app_backup_offline_guard_fails_closed_without_checker(
    monkeypatch, tmp_path: Path
) -> None:
    import pytest

    from bedrock_server_manager.backups import app as app_backups
    from bedrock_server_manager.backups.kernel import protocols as backup_protocols

    monkeypatch.setattr(app_backups, "check_bsm_offline", None)
    monkeypatch.setattr(backup_protocols, "_default_offline_checker", None)

    with pytest.raises(app_backups.ApplicationBackupError, match="unavailable"):
        app_backups.assert_bsm_offline(
            str(tmp_path), str(tmp_path), "sqlite:///:memory:"
        )
