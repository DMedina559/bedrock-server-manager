"""Tests for cached async storage breakdown APIs, maintenance safety, and log pruning."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.api import storage as storage_mod
from bedrock_server_manager.api.storage import (
    _invalidate_storage_cache,
    get_application_storage,
    get_server_storage,
    maintain_database_storage,
    prune_storage_logs,
    purge_plugin_data,
)
from bedrock_server_manager.db.models import AuditLog
from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.models import (
    DatabaseMaintenanceRequest,
    GetApplicationStorageRequest,
    GetServerStorageRequest,
    PruneLogsRequest,
    PurgePluginDataRequest,
)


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

    # Canonical server log directory (<config_dir>/logs/servers/<name>/)
    server_log_dir = Path(real_bedrock_server.paths.server_log_dir)
    server_log_dir.mkdir(parents=True, exist_ok=True)
    (server_log_dir / f"{name}_20260101_000000_1_abc.log").write_bytes(b"l" * 128)

    # Application log file in <config_dir>/logs/
    app_log_dir = Path(app_context.log_dir)
    app_log_dir.mkdir(parents=True, exist_ok=True)
    (app_log_dir / "bedrock_server_manager_20260101_000000_1_abc.log").write_bytes(
        b"a" * 300
    )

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
    assert first.storage.logs_bytes == 128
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
    # Server logs are accounted in servers_total_bytes and excluded from app_logs_bytes
    assert app_storage.app_logs_bytes >= 300
    raw_logs_dir_bytes = storage_mod.dir_size_bytes(app_log_dir)
    assert app_storage.app_logs_bytes == raw_logs_dir_bytes - 128
    assert app_storage.backups_total_bytes >= 4096
    assert app_storage.content_worlds_bytes >= 1024
    assert app_storage.content_addons_bytes >= 512
    assert app_storage.downloads_bytes >= 3072
    assert app_storage.downloads_custom_bytes >= 3072
    assert app_storage.downloads_files_count >= 1
    assert app_storage.plugins_bytes >= 600
    assert app_storage.plugin_data_bytes >= 900
    engine_dialect = app_context.db.engine.dialect.name
    if engine_dialect == "mysql":
        assert app_storage.database.dialect in {"mysql", "mariadb"}
    else:
        assert app_storage.database.dialect == engine_dialect
    assert len(app_storage.database.tables) >= 1
    assert any(
        p.plugin_name == "sample_plugin" and p.is_orphaned and p.data_bytes >= 900
        for p in app_storage.plugins
    )
    assert len(app_storage.disks) >= 1
    assert any(s.server_name == name for s in app_storage.servers)


async def test_storage_maintenance_dry_run_and_execute(
    app_context, real_bedrock_server, monkeypatch
) -> None:
    _invalidate_storage_cache()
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
    assert db_exec.vacuumed is True

    # 2. Log pruning dry-run & execute in canonical server log directory
    server_logs = Path(real_bedrock_server.paths.server_log_dir)
    server_logs.mkdir(parents=True, exist_ok=True)
    active_run_log = server_logs / f"{real_bedrock_server.server_name}_active.log"
    old_log = server_logs / f"{real_bedrock_server.server_name}_old.log.1"
    non_log = server_logs / "notes.txt"
    active_run_log.write_bytes(b"a" * 100)
    old_log.write_bytes(b"o" * 500)
    non_log.write_bytes(b"n" * 50)
    old_mtime = time.time() - (60 * 86400)
    for f in (active_run_log, old_log, non_log):
        os.utime(f, (old_mtime, old_mtime))

    open_run = SimpleNamespace(log_path=str(active_run_log), closed=threading.Event())
    closed_event = threading.Event()
    closed_event.set()
    closed_run = SimpleNamespace(log_path=str(old_log), closed=closed_event)
    monkeypatch.setattr(
        type(real_bedrock_server.process),
        "console_runs",
        property(lambda self: (open_run, closed_run)),
    )
    log_preview = await prune_storage_logs(
        PruneLogsRequest(
            dry_run=True,
            older_than_days=30,
            include_app_logs=False,
            include_server_logs=True,
        ),
        app_context=app_context,
    )
    assert log_preview.files_matched == 1
    assert log_preview.files_deleted == 0
    assert old_log.name in log_preview.sample_files
    assert active_run_log.name not in log_preview.sample_files
    assert non_log.name not in log_preview.sample_files
    assert old_log.exists()

    log_exec = await prune_storage_logs(
        PruneLogsRequest(
            dry_run=False,
            older_than_days=30,
            include_app_logs=False,
            include_server_logs=True,
        ),
        app_context=app_context,
    )
    assert log_exec.files_deleted == 1
    assert log_exec.reclaimed_bytes == 500
    assert not old_log.exists()
    assert active_run_log.exists()
    assert non_log.exists()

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


async def test_purge_plugin_data_rejects_traversal_reserved_symlinks_and_active(
    app_context, tmp_path: Path
) -> None:
    plugins_root = Path(app_context.config_dir) / "plugins"
    public_dir = plugins_root / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    public_file = public_dir / "shared.json"
    public_file.write_text('{"keep": true}', encoding="utf-8")

    sibling_dir = plugins_root / "sibling_plugin"
    sibling_dir.mkdir(parents=True, exist_ok=True)
    sibling_file = sibling_dir / "data.json"
    sibling_file.write_text('{"keep": true}', encoding="utf-8")

    outside_dir = tmp_path / "outside_target"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("keep", encoding="utf-8")

    # Root alias, traversal, reserved names (including case variants)
    for bad_name in (
        ".",
        "..",
        "../other",
        "a/b",
        "public",
        "PUBLIC",
        "shared",
        "Private",
        "CREDENTIALS",
    ):
        with pytest.raises(UserInputError):
            await purge_plugin_data(
                PurgePluginDataRequest(name=bad_name, dry_run=False),
                app_context=app_context,
            )

    # Internal, external, and broken symlinks must be rejected without touching targets
    internal_link = plugins_root / "alias_public"
    external_link = plugins_root / "alias_outside"
    broken_link = plugins_root / "alias_broken"
    try:
        internal_link.symlink_to(public_dir, target_is_directory=True)
        external_link.symlink_to(outside_dir, target_is_directory=True)
        broken_link.symlink_to(tmp_path / "does_not_exist", target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks not supported in this environment")

    for link_name in ("alias_public", "alias_outside", "alias_broken"):
        with pytest.raises(UserInputError):
            await purge_plugin_data(
                PurgePluginDataRequest(name=link_name, dry_run=False),
                app_context=app_context,
            )

    # Loaded/active plugin refuses actual purge while allowing dry-run preview
    active_dir = plugins_root / "loaded_mod"
    active_dir.mkdir(parents=True, exist_ok=True)
    (active_dir / "state.db").write_bytes(b"s" * 64)
    pm = app_context.plugin_manager
    fake_plugin = SimpleNamespace(name="loaded_mod")
    pm.plugins.append(fake_plugin)
    try:
        preview = await purge_plugin_data(
            PurgePluginDataRequest(name="loaded_mod", dry_run=True),
            app_context=app_context,
        )
        assert preview.reclaimed_bytes == 64
        with pytest.raises(UserInputError, match="active plugin"):
            await purge_plugin_data(
                PurgePluginDataRequest(name="loaded_mod", dry_run=False),
                app_context=app_context,
            )
    finally:
        pm.plugins.remove(fake_plugin)

    # Nothing protected was removed
    assert public_file.exists()
    assert sibling_file.exists()
    assert outside_file.exists()
    assert active_dir.exists()


async def test_prune_storage_logs_protects_live_app_handler_and_multiple_console_runs(
    app_context, real_bedrock_server, monkeypatch
) -> None:
    app_logs_dir = Path(app_context.log_dir)
    app_logs_dir.mkdir(parents=True, exist_ok=True)

    live_app_log = (
        app_logs_dir / "bedrock_server_manager_20260101_000000_9999_liveuuid.log"
    )
    old_app_log = (
        app_logs_dir / "bedrock_server_manager_20250101_000000_1111_olduuid.log"
    )
    old_app_log.write_bytes(b"o" * 200)

    handler = RotatingFileHandler(live_app_log, encoding="utf-8")
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    try:
        root_logger.info("keep live app log open")
        handler.flush()
        old_mtime = time.time() - (90 * 86400)
        os.utime(live_app_log, (old_mtime, old_mtime))
        os.utime(old_app_log, (old_mtime, old_mtime))

        preview = await prune_storage_logs(
            PruneLogsRequest(
                dry_run=True,
                older_than_days=30,
                include_app_logs=True,
                include_server_logs=False,
            ),
            app_context=app_context,
        )
        assert live_app_log.name not in preview.sample_files
        assert old_app_log.name in preview.sample_files

        result = await prune_storage_logs(
            PruneLogsRequest(
                dry_run=False,
                older_than_days=30,
                include_app_logs=True,
                include_server_logs=False,
            ),
            app_context=app_context,
        )
        assert result.files_deleted >= 1
        assert live_app_log.exists()
        assert not old_app_log.exists()
    finally:
        root_logger.removeHandler(handler)
        handler.close()

    # Multiple open server console runs must all be protected
    server_logs = Path(real_bedrock_server.paths.server_log_dir)
    server_logs.mkdir(parents=True, exist_ok=True)
    run1_log = server_logs / f"{real_bedrock_server.server_name}_run1.log"
    run2_log = server_logs / f"{real_bedrock_server.server_name}_run2.log"
    for p in (run1_log, run2_log):
        p.write_bytes(b"r" * 80)
        os.utime(p, (time.time() - 90 * 86400, time.time() - 90 * 86400))

    r1 = SimpleNamespace(log_path=str(run1_log), closed=threading.Event())
    r2 = SimpleNamespace(log_path=str(run2_log), closed=threading.Event())
    monkeypatch.setattr(
        type(real_bedrock_server.process),
        "console_runs",
        property(lambda self: (r1, r2)),
    )
    res = await prune_storage_logs(
        PruneLogsRequest(
            dry_run=False,
            older_than_days=30,
            include_app_logs=False,
            include_server_logs=True,
        ),
        app_context=app_context,
    )
    assert res.files_deleted == 0
    assert run1_log.exists()
    assert run2_log.exists()


async def test_storage_cache_hits_skip_async_io_and_targeted_invalidation_works(
    app_context, real_bedrock_server, monkeypatch
) -> None:
    _invalidate_storage_cache()
    name = real_bedrock_server.server_name

    # Warm server cache, then verify hit skips get_world_name and disk traversal
    first_srv = await get_server_storage(
        GetServerStorageRequest(server_name=name), app_context=app_context
    )
    assert first_srv.storage.cached is False

    world_spy = AsyncMock(side_effect=AssertionError("should not probe on cache hit"))
    monkeypatch.setattr(real_bedrock_server, "get_world_name", world_spy)
    cached_srv = await get_server_storage(
        GetServerStorageRequest(server_name=name), app_context=app_context
    )
    assert cached_srv.storage.cached is True
    assert world_spy.await_count == 0

    # Warm app cache, then verify hit skips DB query and server probes
    monkeypatch.undo()
    first_app = await get_application_storage(
        GetApplicationStorageRequest(refresh=True), app_context=app_context
    )
    assert first_app.cached is False

    db_spy = AsyncMock(side_effect=AssertionError("should not query DB on cache hit"))
    monkeypatch.setattr(storage_mod, "_collect_database_storage", db_spy)
    cached_app = await get_application_storage(
        GetApplicationStorageRequest(), app_context=app_context
    )
    assert cached_app.cached is True
    assert db_spy.await_count == 0

    # Targeted server invalidation clears both that server and app aggregate
    monkeypatch.undo()
    _invalidate_storage_cache(name)
    recomputed_srv = await get_server_storage(
        GetServerStorageRequest(server_name=name), app_context=app_context
    )
    recomputed_app = await get_application_storage(
        GetApplicationStorageRequest(), app_context=app_context
    )
    assert recomputed_srv.storage.cached is False
    assert recomputed_app.cached is False

    # Concurrent misses coalesce into one computation
    _invalidate_storage_cache()
    call_count = 0
    real_collect_db = storage_mod._collect_database_storage

    async def counting_collect_db(ctx):
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.05)
        return await real_collect_db(ctx)

    monkeypatch.setattr(storage_mod, "_collect_database_storage", counting_collect_db)
    r1, r2 = await asyncio.gather(
        get_application_storage(
            GetApplicationStorageRequest(), app_context=app_context
        ),
        get_application_storage(
            GetApplicationStorageRequest(), app_context=app_context
        ),
    )
    assert call_count == 1
    assert r1.bsm_total_bytes == r2.bsm_total_bytes


async def test_purge_plugin_data_respects_pending_unloading_draining_and_lifecycle_lock(
    app_context, monkeypatch
) -> None:
    plugins_root = Path(app_context.config_dir) / "plugins"
    pm = app_context.plugin_manager

    # 1. Pending (loading) plugin cannot be purged
    pending_dir = plugins_root / "pending_mod"
    pending_dir.mkdir(parents=True, exist_ok=True)
    (pending_dir / "init.json").write_text("{}", encoding="utf-8")
    pm._pending_plugins["pending_mod"] = SimpleNamespace(name="pending_mod")
    try:
        with pytest.raises(UserInputError, match="active plugin"):
            await purge_plugin_data(
                PurgePluginDataRequest(name="pending_mod", dry_run=False),
                app_context=app_context,
            )
        assert pending_dir.exists()
    finally:
        pm._pending_plugins.pop("pending_mod", None)

    # 2. Unloading plugin cannot be purged
    pm._unloading.add("pending_mod")
    try:
        with pytest.raises(UserInputError, match="active plugin"):
            await purge_plugin_data(
                PurgePluginDataRequest(name="pending_mod", dry_run=False),
                app_context=app_context,
            )
        assert pending_dir.exists()
    finally:
        pm._unloading.discard("pending_mod")

    # 3. Draining plugin with pending work cannot be purged
    pm._draining_plugins["pending_mod"] = {"plugin:pending_mod"}
    monkeypatch.setattr(pm, "diagnostic_pending", lambda name: name == "pending_mod")
    try:
        with pytest.raises(UserInputError, match="active plugin"):
            await purge_plugin_data(
                PurgePluginDataRequest(name="pending_mod", dry_run=False),
                app_context=app_context,
            )
        assert pending_dir.exists()
    finally:
        pm._draining_plugins.pop("pending_mod", None)
        monkeypatch.undo()

    # 4. Canonical api._plugin_name ownership is respected (including case variants)
    canonical_inst = SimpleNamespace(
        name="Display Name", api=SimpleNamespace(_plugin_name="pending_mod")
    )
    pm.plugins.append(canonical_inst)
    try:
        for candidate in ("pending_mod", "Pending_Mod", "PENDING_MOD"):
            with pytest.raises(UserInputError, match="active plugin"):
                await purge_plugin_data(
                    PurgePluginDataRequest(name=candidate, dry_run=False),
                    app_context=app_context,
                )
        assert pending_dir.exists()
    finally:
        pm.plugins.remove(canonical_inst)

    # 5. Purge serializes behind PluginManager._lifecycle_lock
    async with pm._lifecycle_lock:
        purge_task = asyncio.create_task(
            purge_plugin_data(
                PurgePluginDataRequest(name="pending_mod", dry_run=False),
                app_context=app_context,
            )
        )
        await asyncio.sleep(0.05)
        assert not purge_task.done()
        assert pending_dir.exists()
    res = await purge_task
    assert res.dry_run is False
    assert not pending_dir.exists()


async def test_storage_cache_refresh_supersedes_older_compute_and_invalidation_splits_inflight(
    app_context, monkeypatch
) -> None:
    _invalidate_storage_cache()

    # Scenario 1: Request A starts, Request B refreshes and finishes first,
    # Request A finishes later and must NOT overwrite Request B's newer snapshot.
    a_started = asyncio.Event()
    release_a = asyncio.Event()
    real_collect_db = storage_mod._collect_database_storage
    call_num = 0

    async def ordered_collect_db(ctx):
        nonlocal call_num
        call_num += 1
        my_call = call_num
        info = await real_collect_db(ctx)
        if my_call == 1:
            a_started.set()
            await release_a.wait()
            return info.model_copy(update={"db_bytes": 111, "total_bytes": 111})
        return info.model_copy(update={"db_bytes": 222, "total_bytes": 222})

    monkeypatch.setattr(storage_mod, "_collect_database_storage", ordered_collect_db)

    task_a = asyncio.create_task(
        get_application_storage(GetApplicationStorageRequest(), app_context=app_context)
    )
    await a_started.wait()

    res_b = await get_application_storage(
        GetApplicationStorageRequest(refresh=True), app_context=app_context
    )
    assert res_b.database.db_bytes == 222

    release_a.set()
    res_a = await task_a
    assert res_a.database.db_bytes == 111

    cached = await get_application_storage(
        GetApplicationStorageRequest(), app_context=app_context
    )
    assert cached.cached is True
    assert cached.database.db_bytes == 222

    # Scenario 2: Request arriving after invalidation must NOT join an older
    # pre-invalidation in-flight computation.
    _invalidate_storage_cache()
    stale_started = asyncio.Event()
    release_stale = asyncio.Event()
    phase = 0

    async def invalidation_collect_db(ctx):
        nonlocal phase
        phase += 1
        my_phase = phase
        info = await real_collect_db(ctx)
        if my_phase == 1:
            stale_started.set()
            await release_stale.wait()
            return info.model_copy(update={"db_bytes": 100, "total_bytes": 100})
        return info.model_copy(update={"db_bytes": 333, "total_bytes": 333})

    monkeypatch.setattr(
        storage_mod, "_collect_database_storage", invalidation_collect_db
    )

    stale_task = asyncio.create_task(
        get_application_storage(GetApplicationStorageRequest(), app_context=app_context)
    )
    await stale_started.wait()

    # Maintenance invalidates cache while stale_task is still running
    _invalidate_storage_cache()

    # New request must start its own fresh compute instead of joining stale_task
    fresh_res = await get_application_storage(
        GetApplicationStorageRequest(), app_context=app_context
    )
    assert fresh_res.database.db_bytes == 333

    release_stale.set()
    await stale_task

    after_cached = await get_application_storage(
        GetApplicationStorageRequest(), app_context=app_context
    )
    assert after_cached.cached is True
    assert after_cached.database.db_bytes == 333
