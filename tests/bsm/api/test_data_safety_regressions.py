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

    # Existing user row must remain intact
    async with app_context.db.session_manager() as session:
        rows = (await session.execute(User.__table__.select())).all()
        assert any(r.username == "keep_me" for r in rows)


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
