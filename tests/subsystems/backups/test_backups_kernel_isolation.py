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


def test_unpack_enforces_private_permissions_without_durable_flag(
    tmp_path: Path,
) -> None:
    import os
    from datetime import datetime, timezone
    from uuid import uuid4

    from bedrock_server_manager.backups.kernel.archive import (
        digest,
        unpack,
        write_archive,
    )
    from bedrock_server_manager.backups.kernel.models import (
        ArchiveFile,
        GenericArchiveManifest,
    )

    staging = tmp_path / "staging"
    (staging / "data").mkdir(parents=True)
    secret_file = staging / "data" / "secret.json"
    exec_file = staging / "data" / "run.sh"
    secret_file.write_text('{"secret": "value"}', encoding="utf-8")
    exec_file.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    now = datetime.now(timezone.utc)
    manifest = GenericArchiveManifest(
        backup_id=uuid4(),
        created_at=now,
        capture_started_at=now,
        capture_finished_at=now,
        directories=["data"],
        files=[
            ArchiveFile(
                path="data/secret.json",
                size=secret_file.stat().st_size,
                executable=False,
                sha256=digest(secret_file),
            ),
            ArchiveFile(
                path="data/run.sh",
                size=exec_file.stat().st_size,
                executable=True,
                sha256=digest(exec_file),
            ),
        ],
    )
    archive_path = tmp_path / "perms.archive"
    write_archive(staging, archive_path, manifest, password=None, key_id=None)

    for workers in (1, 2):
        extracted = tmp_path / f"extracted_{workers}"
        unpack(
            archive_path,
            extracted,
            materialize=True,
            durable=False,
            max_workers=workers,
            manifest_model=GenericArchiveManifest,
        )
        if os.name != "nt":
            assert (extracted / "data" / "secret.json").stat().st_mode & 0o777 == 0o600
            assert (extracted / "data" / "run.sh").stat().st_mode & 0o777 == 0o700


def test_validate_app_manifest_and_compression_bounds(tmp_path: Path) -> None:
    from datetime import datetime, timezone
    from typing import Literal
    from uuid import uuid4

    import pytest

    from bedrock_server_manager.backups.app import (
        ApplicationBackupError,
        create_app_backup,
    )
    from bedrock_server_manager.backups.kernel.archive import (
        build_payload,
        validate_app_manifest,
    )
    from bedrock_server_manager.backups.kernel.models import (
        APP_COMPONENTS,
        AppBackupFile,
        AppBackupManifest,
        AppComponent,
        GenericArchiveManifest,
    )
    from bedrock_server_manager.error import BackupRestoreError

    now = datetime.now(timezone.utc)
    empty_generic = GenericArchiveManifest(
        backup_id=uuid4(),
        created_at=now,
        capture_started_at=now,
        capture_finished_at=now,
    )
    with pytest.raises(BackupRestoreError, match="Unsupported backup compression"):
        build_payload(
            tmp_path,
            tmp_path / "bad.tar.gz",
            empty_generic,
            compression="invalid",
        )

    with pytest.raises(ApplicationBackupError, match="Unsupported backup compression"):
        create_app_backup(
            str(tmp_path / "cfg"),
            str(tmp_path / "data"),
            "sqlite:///:memory:",
            output_path=tmp_path / "out.bsmappbackup",
            components={"config"},
            encrypt=False,
            compression="invalid",
            offline_checker=lambda *_: (True, None),
        )

    base_components: dict[AppComponent, Literal["included", "absent"]] = {
        c: "absent" for c in APP_COMPONENTS
    }
    # Valid plugins-only manifest (includes parent "data" directory entry)
    valid_plugins = AppBackupManifest(
        backup_id=uuid4(),
        created_at=now,
        capture_started_at=now,
        capture_finished_at=now,
        bsm_version="4.0.0",
        components={**base_components, "plugins": "included"},
        directories=["data", "data/plugins"],
        files=[
            AppBackupFile(
                path="data/plugins/my_plugin.py",
                component="plugins",
                size=10,
                sha256="a" * 64,
            )
        ],
    )
    validate_app_manifest(valid_plugins)

    # Reject cross-component path spoofing (credentials path tagged as config)
    spoofed = valid_plugins.model_copy(
        update={
            "components": {**base_components, "config": "included"},
            "directories": ["credentials"],
            "files": [
                AppBackupFile(
                    path="credentials/keys.json",
                    component="config",
                    size=10,
                    sha256="b" * 64,
                )
            ],
        }
    )
    with pytest.raises(ValueError, match="Invalid application component path"):
        validate_app_manifest(spoofed)

    # Reject file belonging to an absent component
    absent_file = valid_plugins.model_copy(
        update={
            "components": base_components,
        }
    )
    with pytest.raises(ValueError, match="Invalid application component path"):
        validate_app_manifest(absent_file)
