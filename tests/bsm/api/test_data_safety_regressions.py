"""Regression tests for data safety, recovery, backup catalog, logging, and migration guards."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from click.testing import CliRunner

from bedrock_server_manager.backups import app as app_backup_mod
from bedrock_server_manager.backups.app import (
    ApplicationBackupError,
    create_app_backup,
    list_app_backups,
    restore_app_backup,
)
from bedrock_server_manager.cli.database import database as db_cli
from bedrock_server_manager.db.backup import restore_database
from bedrock_server_manager.db.models import User
from bedrock_server_manager.logging import _prune_old_logs
from bedrock_server_manager.logs.reader import search_raw_log_lines
from bedrock_server_manager.plugins.host import installer as installer_mod
from bedrock_server_manager.plugins.host.installer import (
    delete_user_plugin,
    install_uploaded_plugin,
)
from bedrock_server_manager.scheduler.engine import status as schedule_status


async def test_restore_database_rejects_unrelated_or_malformed_json_without_wiping(
    app_context,
) -> None:
    async with app_context.db.session_manager() as session:
        session.add(
            User(
                username="keep_me",
                hashed_password="x",
                role="admin",
                is_active=True,
            )
        )
        await session.commit()

    for bad_payload in (
        {},
        {"unrelated": True},
        {"_metadata": {"alembic_version": "abc"}},
        {"User": "not-a-list"},
        {"User": ["not-a-dict"]},
    ):
        with pytest.raises(ValueError):
            await restore_database(app_context.db, bad_payload)  # type: ignore[arg-type]

    # Partial payload with only Server must NOT wipe omitted User rows
    await restore_database(app_context.db, {"Server": []})
    with pytest.raises(ValueError, match="missing required table"):
        await restore_database(app_context.db, {"Server": []}, require_full=True)

    # Restoring Server without dependent ServerBan when bans exist must fail closed
    # instead of cascade-deleting ServerBan rows.
    from bedrock_server_manager.db.models import Server, ServerBan

    async with app_context.db.session_manager() as session:
        srv = Server(server_name="ban_srv")
        session.add(srv)
        await session.flush()
        session.add(
            ServerBan(
                server_id=srv.id,
                player_name="Griefer",
                xuid="2535000000009999",
                reason="test",
            )
        )
        await session.commit()

    # Even with a malformed timestamp in server_bans, the lightweight SELECT 1 check
    # must detect the row and refuse to cascade-delete it.
    from sqlalchemy import text

    async with app_context.db.session_manager() as session:
        await session.execute(
            text(
                "UPDATE server_bans SET banned_at = 'not-a-timestamp' WHERE player_name = 'Griefer'"
            )
        )
        await session.commit()

    with pytest.raises(ValueError, match="dependent table 'ServerBan'"):
        await restore_database(
            app_context.db,
            {"User": [], "Setting": [], "Server": []},
            require_full=True,
        )

    # Existing user and server ban rows must remain intact
    async with app_context.db.session_manager() as session:
        rows = (await session.execute(User.__table__.select())).all()
        assert any(r.username == "keep_me" for r in rows)
        ban_count = (
            await session.execute(text("SELECT COUNT(*) FROM server_bans"))
        ).scalar_one()
        assert ban_count == 1


async def test_plugin_replacement_preserves_original_on_move_and_rollback_failures(
    tmp_path: Path, monkeypatch
) -> None:
    user_dir = tmp_path / "plugins"
    user_dir.mkdir()
    orig_plugin = user_dir / "my_plug.py"
    orig_plugin.write_text("# original plugin\n", encoding="utf-8")

    def _make_pm() -> SimpleNamespace:
        return SimpleNamespace(
            user_plugin_dir=user_dir,
            plugin_dirs=[str(user_dir)],
            plugin_config={"my_plug": {"enabled": False}},
            plugins=[],
            _pending_plugins={},
            _unloading=set(),
            _draining_plugins={},
            _runtime_records={},
            _discovery_failed_plugins=set(),
            _incompatible_plugins=set(),
            _lifecycle_lock=asyncio.Lock(),
            _loader=SimpleNamespace(purge_plugin_modules=lambda name: None),
            _synchronize_config_with_disk=AsyncMock(),
            load_plugin_by_name=AsyncMock(return_value=True),
            unload_plugin_by_name=AsyncMock(return_value=True),
            get_plugin_origin=lambda name: {"source": "user"},
            find_user_plugin_entries=lambda name: [
                p for p in (user_dir / name, user_dir / f"{name}.py") if p.exists()
            ],
            has_builtin_plugin=lambda name: False,
            get_plugin=lambda name: None,
            settings=SimpleNamespace(get=lambda key, default=None: str(user_dir)),
        )

    fake_meta = SimpleNamespace(
        plugin_name="my_plug",
        plugin_type="standalone",
        version="2.0.0",
        author="Tester",
        description="Updated",
        permissions=[],
        plugin_api_version="4.2.0",
        api_compatibility="compatible",
        api_compatibility_message=None,
    )
    monkeypatch.setattr(
        installer_mod, "_inspect_staged_plugin", lambda *a, **kw: fake_meta
    )

    # Case 1: First move (backing up original) fails -> original must NOT be deleted
    real_move = shutil.move

    def fail_first_move(src: str, dst: str):
        raise OSError("simulated move failure")

    monkeypatch.setattr(installer_mod.shutil, "move", fail_first_move)
    with pytest.raises(OSError, match="simulated move failure"):
        await install_uploaded_plugin(
            _make_pm(),  # type: ignore[arg-type]
            io.BytesIO(b"# replacement\n"),
            "my_plug.py",
            overwrite=True,
        )
    assert orig_plugin.exists()
    assert orig_plugin.read_text(encoding="utf-8") == "# original plugin\n"

    # Case 2: Replacement install fails AND rollback move fails -> backup_root preserved
    preserved_backup_path: list[Path] = []
    move_calls = 0

    def fail_install_and_rollback(src: str, dst: str):
        nonlocal move_calls
        move_calls += 1
        if move_calls == 1:
            preserved_backup_path.append(Path(dst))
            return real_move(src, dst)
        raise OSError("simulated move failure")

    monkeypatch.setattr(installer_mod.shutil, "move", fail_install_and_rollback)
    with pytest.raises(OSError, match="simulated move failure"):
        await install_uploaded_plugin(
            _make_pm(),  # type: ignore[arg-type]
            io.BytesIO(b"# replacement\n"),
            "my_plug.py",
            overwrite=True,
        )
    assert preserved_backup_path
    assert preserved_backup_path[0].is_file()
    assert preserved_backup_path[0].read_text(encoding="utf-8") == "# original plugin\n"


async def test_delete_user_plugin_reports_partial_when_builtin_reload_fails(
    tmp_path: Path,
) -> None:
    user_dir = tmp_path / "plugins"
    user_dir.mkdir()
    override = user_dir / "builtin_mod.py"
    override.write_text("# override\n", encoding="utf-8")

    class _DummyCtx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    pm = SimpleNamespace(
        user_plugin_dir=user_dir,
        plugin_dirs=[str(user_dir)],
        plugin_config={"builtin_mod": {"enabled": True}},
        plugins=[],
        _pending_plugins={},
        _unloading=set(),
        _draining_plugins={},
        _runtime_records={},
        _discovery_failed_plugins=set(),
        _incompatible_plugins=set(),
        _lifecycle_lock=asyncio.Lock(),
        _loader=SimpleNamespace(
            purge_plugin_modules=lambda name: None,
            has_builtin_plugin=lambda name: True,
        ),
        _synchronize_config_with_disk=AsyncMock(),
        load_plugin_by_name=AsyncMock(return_value=False),
        unload_plugin_by_name=AsyncMock(return_value=True),
        get_plugin_origin=lambda name: {"source": "override"},
        find_user_plugin_entries=lambda name: [
            p for p in (user_dir / name, user_dir / f"{name}.py") if p.exists()
        ],
        has_builtin_plugin=lambda name: True,
        get_plugin=lambda name: None,
        settings=SimpleNamespace(get=lambda key, default=None: str(user_dir)),
        storage=SimpleNamespace(
            write_lock=_DummyCtx(),
            transaction=lambda: _DummyCtx(),
            marketplace_repo=SimpleNamespace(delete_installation=AsyncMock()),
        ),
    )

    resp = await delete_user_plugin(pm, "builtin_mod")  # type: ignore[arg-type]
    assert resp.status == "partial"
    assert resp.reverted_to_builtin is True
    assert "failed" in resp.message.lower()
    assert not override.exists()


def test_app_backup_fails_on_walk_error_and_rolls_back_on_fsync_error(
    tmp_path: Path, monkeypatch
) -> None:
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    (cfg_dir / "sub").mkdir(parents=True)
    (cfg_dir / "settings.json").write_text('{"live": true}', encoding="utf-8")
    (cfg_dir / "sub" / "nested.txt").write_text("important", encoding="utf-8")
    data_dir.mkdir()
    backup_dir.mkdir()

    # 1. os.walk error during create_app_backup must fail closed
    real_walk = os.walk

    def failing_walk(top, *args, **kwargs):
        onerror = kwargs.get("onerror")
        if Path(top) == cfg_dir and onerror is not None:
            onerror(PermissionError("unreadable subtree"))
        return real_walk(top, *args, **kwargs)

    monkeypatch.setattr(app_backup_mod.os, "walk", failing_walk)
    with pytest.raises(ApplicationBackupError, match="Failed to scan directory"):
        create_app_backup(
            config_dir=str(cfg_dir),
            data_dir=str(data_dir),
            db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
            output_path=backup_dir / "bad.bsmappbackup",
            components={"config"},
            encrypt=False,
            offline_checker=lambda *a, **kw: (True, None),
        )
    assert not (backup_dir / "bad.bsmappbackup").exists()
    monkeypatch.undo()

    # 2. Valid backup, then mutate live config and fail fsync during restore -> live config rolled back
    archive, _ = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=backup_dir / "good.bsmappbackup",
        components={"config"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    (cfg_dir / "settings.json").write_text('{"live": "updated"}', encoding="utf-8")

    monkeypatch.setattr(
        app_backup_mod,
        "fsync_directory",
        lambda path: (_ for _ in ()).throw(OSError("simulated fsync failure")),
    )
    with pytest.raises(OSError, match="simulated fsync failure"):
        restore_app_backup(
            archive_path=archive,
            config_dir=str(cfg_dir),
            data_dir=str(data_dir),
            db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
            components={"config"},
            offline_checker=lambda *a, **kw: (True, None),
        )
    assert (cfg_dir / "settings.json").read_text(encoding="utf-8") == (
        '{"live": "updated"}'
    )


def test_app_backup_catalog_null_archives_and_filename_reuse(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    cfg_dir.mkdir()
    data_dir.mkdir()
    backup_dir.mkdir()
    (cfg_dir / "a.txt").write_text("v1", encoding="utf-8")

    reused_path = backup_dir / "same_name.bsmappbackup"
    _, m1 = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=reused_path,
        components={"config"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )

    # Corrupt catalog with {"archives": null} -> list_app_backups still inspects archive
    catalog_file = backup_dir / "app_backup_catalog.json"
    catalog_file.write_text(json.dumps({"archives": None}), encoding="utf-8")
    listed = list_app_backups([backup_dir], config_dir=str(cfg_dir))
    assert len(listed) == 1
    assert listed[0][2] is not None
    assert listed[0][2].backup_id == m1.backup_id

    # Second backup reusing the same filename must report the new backup_id
    (cfg_dir / "a.txt").write_text("v2-longer-content", encoding="utf-8")
    _, m2 = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=reused_path,
        components={"config"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    assert m2.backup_id != m1.backup_id
    listed2 = list_app_backups([backup_dir], config_dir=str(cfg_dir))
    assert len(listed2) == 1
    assert listed2[0][2] is not None
    assert listed2[0][2].backup_id == m2.backup_id


def test_prune_old_logs_does_not_treat_log_dir_as_glob(tmp_path: Path) -> None:
    bracket_dir = tmp_path / "test[1]"
    sibling_dir = tmp_path / "test1"
    bracket_dir.mkdir()
    sibling_dir.mkdir()

    sibling_log = sibling_dir / "bedrock_server_manager_old.log"
    sibling_log.write_text("keep sibling\n", encoding="utf-8")
    bracket_old = bracket_dir / "bedrock_server_manager_1.log"
    bracket_new = bracket_dir / "bedrock_server_manager_2.log"
    bracket_old.write_text("old\n", encoding="utf-8")
    bracket_new.write_text("new\n", encoding="utf-8")
    os.utime(bracket_old, (time.time() - 100, time.time() - 100))

    _prune_old_logs(str(bracket_dir), keep=1)
    assert sibling_log.exists()
    assert not bracket_old.exists()


def test_search_raw_log_lines_exact_boundary_preserves_first_line(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "sample.log"
    # First line is 10 bytes ("012345678\n"), second line is 10 bytes ("MATCHLINE\n")
    log_path.write_bytes(b"012345678\nMATCHLINE\n")

    # Exact boundary: max_scan_bytes=10 starts right at 'M' after '\n'
    res_exact = search_raw_log_lines(log_path, search="matchline", max_scan_bytes=10)
    assert res_exact.total_matched == 1
    assert res_exact.matches[0].line == "MATCHLINE"

    # Mid-line boundary: max_scan_bytes=8 starts at 'T' inside 'MATCHLINE'
    res_mid = search_raw_log_lines(log_path, search="matchline", max_scan_bytes=8)
    assert res_mid.total_matched == 0


def test_schedule_status_picks_earliest_upcoming_utc_run() -> None:
    records = {
        "early_morning": (
            {
                "task": "backup:create",
                "enabled": True,
                "time": "01:00",
                "timezone": "UTC",
                "weekdays": list(range(7)),
                "targets": {"servers": ["srv1"]},
            },
            {"status": "completed"},
        ),
        "late_evening": (
            {
                "task": "backup:create",
                "enabled": True,
                "time": "23:00",
                "timezone": "UTC",
                "weekdays": list(range(7)),
                "targets": {"servers": ["srv1"]},
            },
            {"status": "completed"},
        ),
    }
    backups_stub = SimpleNamespace(
        server=SimpleNamespace(
            server_name="srv1",
            state=SimpleNamespace(scheduler=SimpleNamespace(records=records)),
        )
    )
    noon = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    summary = schedule_status(backups_stub, moment=noon)
    assert summary is not None
    assert summary["time"] == "23:00"
    assert summary["next_run_at"] == "2027-01-01T23:00:00+00:00"


def test_unattended_migration_aborts_on_backup_failure_unless_overridden(
    app_context, monkeypatch
) -> None:
    import bedrock_server_manager.cli.database as cli_db_mod

    monkeypatch.setattr(cli_db_mod, "assert_bsm_offline_cli", lambda *a, **kw: None)
    downgrade_called = AsyncMock()
    monkeypatch.setattr(cli_db_mod, "run_migrations_downgrade", downgrade_called)
    monkeypatch.setattr(
        cli_db_mod.sqlite3,
        "connect",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("disk full")),
    )

    runner = CliRunner()
    # --yes without --allow-missing-backup must abort and NOT run downgrade
    res_abort = runner.invoke(
        db_cli,
        ["downgrade", "--yes"],
        obj={"app_context": app_context},
    )
    assert res_abort.exit_code != 0
    assert downgrade_called.await_count == 0

    # --yes --allow-missing-backup explicitly allows proceeding
    res_override = runner.invoke(
        db_cli,
        ["downgrade", "--yes", "--allow-missing-backup"],
        obj={"app_context": app_context},
    )
    assert res_override.exit_code == 0
    assert downgrade_called.await_count == 1


def test_app_backup_preserves_nested_plugin_data_and_rejects_shared_root_collision(
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    nested = cfg_dir / "plugins" / "example" / "data"
    nested.mkdir(parents=True)
    (nested / "records.json").write_text('{"ok": true}', encoding="utf-8")
    (data_dir / "plugins").mkdir(parents=True)
    (data_dir / "plugins" / "example.py").write_text("# code\n", encoding="utf-8")
    backup_dir.mkdir()

    archive, _ = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=backup_dir / "full.bsmappbackup",
        components={"plugins", "data"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )

    # 1. Clean restore preserves nested plugin data/records.json
    restore_app_backup(
        archive_path=archive,
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        components={"plugins", "data"},
        offline_checker=lambda *a, **kw: (True, None),
    )
    assert (nested / "records.json").read_text(encoding="utf-8") == '{"ok": true}'
    assert (data_dir / "plugins" / "example.py").is_file()

    # 2. Restoring both plugins and data into a single shared root fails closed
    shared_root = tmp_path / "shared"
    shared_root.mkdir()
    with pytest.raises(ApplicationBackupError, match="shared config/data"):
        restore_app_backup(
            archive_path=archive,
            config_dir=str(shared_root),
            data_dir=str(shared_root),
            db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
            components={"plugins", "data"},
            offline_checker=lambda *a, **kw: (True, None),
        )

    # 3. Data-only restore into a shared root with existing installed plugins fails closed
    shared_with_plugin = tmp_path / "shared_existing"
    (shared_with_plugin / "plugins").mkdir(parents=True)
    installed_py = shared_with_plugin / "plugins" / "keep_me.py"
    installed_py.write_text("# keep\n", encoding="utf-8")
    with pytest.raises(ApplicationBackupError, match="shared config/data"):
        restore_app_backup(
            archive_path=archive,
            config_dir=str(shared_with_plugin),
            data_dir=str(shared_with_plugin),
            db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
            components={"data"},
            offline_checker=lambda *a, **kw: (True, None),
        )
    assert installed_py.read_text(encoding="utf-8") == "# keep\n"

    # 4. Empty plugins-only backup into a shared root with existing plugin data fails closed
    empty_data_dir = tmp_path / "empty_data"
    empty_data_dir.mkdir()
    empty_plugins_archive, _ = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(empty_data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=backup_dir / "empty_plugins.bsmappbackup",
        components={"plugins"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    shared_with_data = tmp_path / "shared_existing_data"
    (shared_with_data / "plugins" / "example").mkdir(parents=True)
    plugin_settings = shared_with_data / "plugins" / "example" / "state.json"
    plugin_settings.write_text('{"keep": 1}', encoding="utf-8")
    with pytest.raises(ApplicationBackupError, match="shared config/data"):
        restore_app_backup(
            archive_path=empty_plugins_archive,
            config_dir=str(shared_with_data),
            data_dir=str(shared_with_data),
            db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
            components={"plugins"},
            offline_checker=lambda *a, **kw: (True, None),
        )
    assert plugin_settings.read_text(encoding="utf-8") == '{"keep": 1}'

    # 5. Data-only backup with themes (and no plugin data) restores cleanly into a shared
    # root containing installed plugins without touching existing plugins/
    theme_only_cfg = tmp_path / "theme_only_cfg"
    theme_only_data = tmp_path / "theme_only_data"
    theme_only_cfg.mkdir()
    (theme_only_data / "themes").mkdir(parents=True)
    (theme_only_data / "themes" / "ocean.css").write_text(
        "body { color: teal; }\n", encoding="utf-8"
    )
    theme_only_archive, _ = create_app_backup(
        config_dir=str(theme_only_cfg),
        data_dir=str(theme_only_data),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=backup_dir / "themes_only.bsmappbackup",
        components={"data"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    restore_app_backup(
        archive_path=theme_only_archive,
        config_dir=str(shared_with_plugin),
        data_dir=str(shared_with_plugin),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        components={"data"},
        offline_checker=lambda *a, **kw: (True, None),
    )
    assert (shared_with_plugin / "themes" / "ocean.css").read_text(
        encoding="utf-8"
    ) == "body { color: teal; }\n"
    assert installed_py.read_text(encoding="utf-8") == "# keep\n"


def test_encrypted_catalog_manifest_and_mixed_timestamps_in_list_app_backups(
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    cfg_dir.mkdir()
    data_dir.mkdir()
    backup_dir.mkdir()
    (cfg_dir / "a.txt").write_text("secret", encoding="utf-8")

    enc_path = backup_dir / "enc.bsmappbackup"
    _, enc_manifest = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=enc_path,
        components={"config"},
        encrypt=True,
        recovery_key="test-recovery-key-for-catalog-1234",
        offline_checker=lambda *a, **kw: (True, None),
    )

    # Listing encrypted backup WITHOUT local config_dir must still return cached manifest
    listed_no_key = list_app_backups([backup_dir], config_dir=None)
    assert len(listed_no_key) == 1
    assert listed_no_key[0][2] is not None
    assert listed_no_key[0][2].backup_id == enc_manifest.backup_id

    # Second backup with mixed naive/aware timestamps in catalog must sort without TypeError
    plain_path = backup_dir / "plain.bsmappbackup"
    _, plain_manifest = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=plain_path,
        components={"config"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    catalog_file = backup_dir / "catalog.json"
    cat = json.loads(catalog_file.read_text(encoding="utf-8"))
    rec = cat["archives"][str(plain_manifest.backup_id)]
    rec["manifest"]["created_at"] = "2026-06-01T12:00:00"  # naive ISO timestamp
    catalog_file.write_text(json.dumps(cat), encoding="utf-8")

    listed_mixed = list_app_backups([backup_dir], config_dir=None)
    assert len(listed_mixed) == 2


async def test_player_name_history_preserves_existing_file_on_read_error(
    tmp_path: Path, monkeypatch
) -> None:
    from bedrock_server_manager.db.player_name_history import PlayerNameHistoryStore

    store = PlayerNameHistoryStore(str(tmp_path))
    await store.record_renames(
        [
            {
                "xuid": "1001",
                "old_name": "FirstOld",
                "new_name": "FirstNew",
                "changed_at": datetime.now(timezone.utc),
            }
        ]
    )

    real_open = open

    def flaky_open(path, mode="r", *args, **kwargs):
        if str(path) == store.path and "r" in mode:
            raise OSError("temporary read failure")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", flaky_open)
    await store.record_renames(
        [
            {
                "xuid": "2002",
                "old_name": "SecondOld",
                "new_name": "SecondNew",
                "changed_at": datetime.now(timezone.utc),
            }
        ]
    )
    monkeypatch.undo()

    # First player's history must still be intact
    first_hist = await store.get_history("1001")
    assert len(first_hist) == 1
    assert first_hist[0]["name"] == "FirstOld"


def test_storage_ttl_cache_cleans_up_sequence_tokens_on_failed_computes() -> None:
    from bedrock_server_manager.filesystem.storage import StorageTTLCache

    cache = StorageTTLCache(ttl_seconds=60.0, max_entries=2)
    for idx in range(50):
        with pytest.raises(RuntimeError):
            cache.get_or_compute(
                f"fail:{idx}",
                lambda: (_ for _ in ()).throw(RuntimeError("boom")),
            )
    assert len(cache._key_seq) == 0
