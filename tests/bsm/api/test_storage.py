"""Tests for cached async storage breakdown APIs and file size reporting."""

from __future__ import annotations

from pathlib import Path

import pytest

from bedrock_server_manager.api.storage import (
    _invalidate_storage_cache,
    get_application_storage,
    get_server_storage,
)
from bedrock_server_manager.filesystem.storage import (
    dir_size_bytes,
    disk_usage_for_paths,
)
from bedrock_server_manager.models import (
    GetApplicationStorageRequest,
    GetServerStorageRequest,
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


@pytest.mark.asyncio
async def test_server_and_application_storage_breakdown_and_cache(
    app_context, real_bedrock_server
) -> None:
    _invalidate_storage_cache()
    name = real_bedrock_server.server_name
    server_dir = Path(real_bedrock_server.paths.server_dir)
    world_name = await real_bedrock_server.get_world_name()
    world_dir = server_dir / "worlds" / world_name
    (world_dir / "db").mkdir(parents=True, exist_ok=True)
    (world_dir / "db" / "000001.ldb").write_bytes(b"w" * 2048)
    (world_dir / "behavior_packs" / "bp1").mkdir(parents=True, exist_ok=True)
    (world_dir / "behavior_packs" / "bp1" / "pack.json").write_bytes(b"p" * 512)
    (server_dir / "logs").mkdir(parents=True, exist_ok=True)
    (server_dir / "logs" / "latest.log").write_bytes(b"l" * 128)

    backup_dir = Path(app_context.settings.get("paths.backups")) / name
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / "snap1.zip").write_bytes(b"z" * 4096)

    content_dir = Path(app_context.settings.get("paths.content"))
    (content_dir / "worlds").mkdir(parents=True, exist_ok=True)
    (content_dir / "worlds" / "demo.mcworld").write_bytes(b"m" * 1024)
    (content_dir / "addons").mkdir(parents=True, exist_ok=True)
    (content_dir / "addons" / "pack.mcpack").write_bytes(b"a" * 512)

    downloads_dir = Path(app_context.settings.get("paths.downloads"))
    (downloads_dir / "custom").mkdir(parents=True, exist_ok=True)
    (downloads_dir / "custom" / "custom.zip").write_bytes(b"c" * 3072)

    plugins_dir = Path(app_context.settings.get("paths.plugins"))
    plugins_dir.mkdir(parents=True, exist_ok=True)
    (plugins_dir / "sample_plugin.py").write_bytes(b"x" * 600)
    plugin_data_dir = Path(app_context.config_dir) / "plugins" / "sample_plugin"
    plugin_data_dir.mkdir(parents=True, exist_ok=True)
    (plugin_data_dir / "state.json").write_bytes(b"d" * 900)

    first = await get_server_storage(
        GetServerStorageRequest(server_name=name), app_context=app_context
    )
    assert first.status == "success"
    assert first.storage.cached is False
    assert first.storage.active_world_name == world_name
    assert first.storage.active_world_bytes >= 2560
    assert first.storage.addons_bytes >= 512
    assert first.storage.logs_bytes >= 128
    assert first.storage.backups_bytes >= 4096
    assert first.storage.backups_count == 1
    assert any(
        w.name == world_name and w.is_active and w.db_size_bytes >= 2048
        for w in first.storage.worlds
    )

    second = await get_server_storage(
        GetServerStorageRequest(server_name=name), app_context=app_context
    )
    assert second.storage.cached is True

    refreshed = await get_server_storage(
        GetServerStorageRequest(server_name=name, refresh=True),
        app_context=app_context,
    )
    assert refreshed.storage.cached is False

    app_storage = await get_application_storage(
        GetApplicationStorageRequest(refresh=True), app_context=app_context
    )
    assert app_storage.status == "success"
    assert app_storage.servers_total_bytes >= first.storage.total_bytes
    assert app_storage.backups_total_bytes >= 4096
    assert app_storage.content_worlds_bytes >= 1024
    assert app_storage.content_addons_bytes >= 512
    assert app_storage.downloads_bytes >= 3072
    assert app_storage.downloads_custom_bytes >= 3072
    assert app_storage.downloads_files_count >= 1
    assert app_storage.plugins_bytes >= 600
    assert app_storage.plugin_data_bytes >= 900
    assert app_storage.database.dialect == "sqlite"
    assert len(app_storage.database.tables) >= 1
    assert any(
        p.plugin_name == "sample_plugin" and p.is_orphaned and p.data_bytes >= 900
        for p in app_storage.plugins
    )
    assert len(app_storage.disks) >= 1
    assert any(s.server_name == name for s in app_storage.servers)


@pytest.mark.asyncio
async def test_storage_maintenance_dry_run_and_execute(
    app_context, real_bedrock_server
) -> None:
    import os
    import time
    from datetime import datetime, timedelta, timezone

    from bedrock_server_manager.api.storage import (
        maintain_database_storage,
        prune_storage_logs,
        purge_plugin_data,
    )
    from bedrock_server_manager.db.models import AuditLog
    from bedrock_server_manager.models import (
        DatabaseMaintenanceRequest,
        PruneLogsRequest,
        PurgePluginDataRequest,
    )

    # 1. Database maintenance dry-run & execute
    old_ts = datetime.now(timezone.utc) - timedelta(days=90)
    async with app_context.db.session_manager() as session:
        session.add(AuditLog(action="old_test_action", timestamp=old_ts))
        await session.commit()

    db_preview = await maintain_database_storage(
        DatabaseMaintenanceRequest(
            dry_run=True, older_than_days=30, purge_audit_logs=True, vacuum=True
        ),
        app_context=app_context,
    )
    assert db_preview.dry_run is True
    assert db_preview.rows_affected["audit_logs"] >= 1
    assert db_preview.vacuumed is False

    db_exec = await maintain_database_storage(
        DatabaseMaintenanceRequest(
            dry_run=False, older_than_days=30, purge_audit_logs=True, vacuum=True
        ),
        app_context=app_context,
    )
    assert db_exec.dry_run is False
    assert db_exec.rows_affected["audit_logs"] >= 1

    # 2. Log pruning dry-run & execute (active latest.log must be preserved)
    server_logs = Path(real_bedrock_server.paths.server_dir) / "logs"
    server_logs.mkdir(parents=True, exist_ok=True)
    active_log = server_logs / "latest.log"
    old_log = server_logs / "server.log.1"
    active_log.write_bytes(b"a" * 100)
    old_log.write_bytes(b"o" * 500)
    old_mtime = time.time() - (60 * 86400)
    os.utime(active_log, (old_mtime, old_mtime))
    os.utime(old_log, (old_mtime, old_mtime))

    log_preview = await prune_storage_logs(
        PruneLogsRequest(dry_run=True, older_than_days=30), app_context=app_context
    )
    assert log_preview.files_matched >= 1
    assert log_preview.files_deleted == 0
    assert old_log.exists()

    log_exec = await prune_storage_logs(
        PruneLogsRequest(dry_run=False, older_than_days=30), app_context=app_context
    )
    assert log_exec.files_deleted >= 1
    assert not old_log.exists()
    assert active_log.exists()

    # 3. Orphaned plugin data purge dry-run & execute
    orphan_dir = Path(app_context.config_dir) / "plugins" / "orphan_mod"
    orphan_dir.mkdir(parents=True, exist_ok=True)
    (orphan_dir / "cache.bin").write_bytes(b"c" * 777)

    plug_preview = await purge_plugin_data(
        PurgePluginDataRequest(name="orphan_mod", dry_run=True),
        app_context=app_context,
    )
    assert plug_preview.is_orphaned is True
    assert plug_preview.reclaimed_bytes == 777
    assert orphan_dir.exists()

    plug_exec = await purge_plugin_data(
        PurgePluginDataRequest(name="orphan_mod", dry_run=False),
        app_context=app_context,
    )
    assert plug_exec.reclaimed_bytes == 777
    assert not orphan_dir.exists()
