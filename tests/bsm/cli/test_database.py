import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bedrock_server_manager.cli.database import database
from bedrock_server_manager.foundation.concurrency import run_in_thread


@pytest.fixture
def invoke_database(app_context, runner):
    async def invoke(*arguments):
        return await run_in_thread(
            runner.invoke,
            database,
            list(arguments),
            obj={"app_context": app_context},
        )

    return invoke


async def test_database_status_reads_actual_migration_revision(invoke_database):
    result = await invoke_database("status")
    assert result.exit_code == 0, result.output
    assert "Database is up to date!" in result.output


async def test_database_upgrade_is_idempotent_and_creates_backup(
    invoke_database, app_context
):
    result = await invoke_database("upgrade", "--yes")
    assert result.exit_code == 0, result.output
    backups = list(
        Path(app_context.settings.get("paths.backups")).glob("db_data_backup_*.json")
    )
    assert backups
    assert json.loads(backups[0].read_text())["_metadata"]["alembic_version"]
    assert (await invoke_database("status")).exit_code == 0


async def test_database_backup_and_restore_round_trip(
    invoke_database, app_context, tmp_path, monkeypatch
):
    await app_context.settings.set("custom.integration", {"saved": True})
    backup = tmp_path / "backup.json"
    result = await invoke_database("backup", "--output", str(backup))
    assert result.exit_code == 0, result.output
    assert json.loads(backup.read_text())["_metadata"]["alembic_version"]
    await app_context.settings.set("custom.integration", {"saved": False})
    monkeypatch.setattr(
        "questionary.confirm", lambda *args, **kwargs: SimpleNamespace(ask=lambda: True)
    )
    result = await invoke_database("restore", "--input", str(backup))
    assert result.exit_code == 0, result.output
    await app_context.settings.reload()
    assert app_context.settings.get("custom.integration") == {"saved": True}


async def test_restore_cancellation_preserves_database(
    invoke_database, app_context, tmp_path, monkeypatch
):
    await app_context.settings.set("custom.integration", "original")
    backup = tmp_path / "backup.json"
    assert (await invoke_database("backup", "--output", str(backup))).exit_code == 0
    monkeypatch.setattr(
        "questionary.confirm",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: False),
    )
    result = await invoke_database("restore", "--input", str(backup))
    assert result.exit_code == 1
    await app_context.settings.reload()
    assert app_context.settings.get("custom.integration") == "original"


async def test_version_mismatch_rejection_preserves_database(
    invoke_database, app_context, tmp_path, monkeypatch
):
    await app_context.settings.set("custom.integration", "original")
    backup = tmp_path / "backup.json"
    assert (await invoke_database("backup", "--output", str(backup))).exit_code == 0
    data = json.loads(backup.read_text())
    data["_metadata"]["alembic_version"] = "different-version"
    backup.write_text(json.dumps(data))
    decisions = iter([True, False])
    monkeypatch.setattr(
        "questionary.confirm",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: next(decisions)),
    )
    result = await invoke_database("restore", "--input", str(backup))
    assert result.exit_code == 1
    assert "version mismatch" in result.output
    await app_context.settings.reload()
    assert app_context.settings.get("custom.integration") == "original"


async def test_backup_failure_preserves_original_error(
    invoke_database, tmp_path, caplog
):
    import logging

    with caplog.at_level(logging.ERROR):
        result = await invoke_database("backup", "--output", str(tmp_path))
    assert result.exit_code == 1
    assert "Database backup failed" in result.output
    failures = [
        record
        for record in caplog.records
        if "Database backup failed" in record.getMessage()
    ]
    assert len(failures) == 1
    assert isinstance(failures[0].exc_info[1], OSError)


async def test_database_upgrade_blocks_when_bsm_running(invoke_database, monkeypatch):
    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.check_bsm_offline",
        lambda *args, **kwargs: (False, 12345),
    )
    result = await invoke_database("upgrade", "--yes")
    assert result.exit_code != 0
    assert "Bedrock Server Manager is currently running (PID 12345)" in result.output
    assert "Database upgrade requires BSM to be stopped first" in result.output


async def test_database_restore_blocks_when_bsm_running(
    invoke_database, tmp_path, monkeypatch
):
    backup = tmp_path / "backup.json"
    backup.write_text("{}")
    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.check_bsm_offline",
        lambda *args, **kwargs: (False, 12345),
    )
    result = await invoke_database("restore", "--input", str(backup))
    assert result.exit_code != 0
    assert "Bedrock Server Manager is currently running (PID 12345)" in result.output
    assert "Database restore requires BSM to be stopped first" in result.output


async def test_cli_database_status_does_not_auto_migrate(runner, tmp_path):
    """Invoking `database status` via the root CLI must not auto-upgrade an unstamped DB."""
    from bedrock_server_manager.__main__ import create_cli_app

    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    db_file = tmp_path / "empty.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"

    cli = create_cli_app()
    result = await run_in_thread(
        runner.invoke,
        cli,
        [
            "--config-dir",
            str(cfg_dir),
            "--data-dir",
            str(data_dir),
            "--db-url",
            db_url,
            "database",
            "status",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Current Database Revision: Unstamped / None" in result.output
    assert "Database pending upgrade." in result.output


async def test_cli_database_upgrade_rejects_unstamped_3_10_and_removed_revisions(
    runner, tmp_path
):
    """database upgrade must reject unstamped 3.10 DBs and removed pre-4.0 revision hashes."""
    import sqlite3

    from bedrock_server_manager.__main__ import create_cli_app

    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"

    # 1. Unstamped 3.10 DB (has users and server_bans, no plugin_settings/diagnostic_history)
    db_310 = tmp_path / "v310.sqlite3"
    with sqlite3.connect(db_310) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
        conn.execute(
            "CREATE TABLE server_bans (id INTEGER PRIMARY KEY, server_id INTEGER)"
        )
    cli = create_cli_app()
    res_310 = await run_in_thread(
        runner.invoke,
        cli,
        [
            "--config-dir",
            str(cfg_dir),
            "--data-dir",
            str(data_dir),
            "--db-url",
            f"sqlite:///{db_310.as_posix()}",
            "database",
            "upgrade",
            "--yes",
        ],
    )
    assert res_310.exit_code != 0
    assert "4.0.x first" in res_310.output

    # 2. Stamped with removed pre-4.0 revision
    db_removed = tmp_path / "removed_rev.sqlite3"
    with sqlite3.connect(db_removed) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute(
            "INSERT INTO alembic_version (version_num) VALUES ('a85adea2863c')"
        )
    res_rev = await run_in_thread(
        runner.invoke,
        cli,
        [
            "--config-dir",
            str(cfg_dir),
            "--data-dir",
            str(data_dir),
            "--db-url",
            f"sqlite:///{db_removed.as_posix()}",
            "database",
            "upgrade",
            "--yes",
        ],
    )
    assert res_rev.exit_code != 0
    assert "pre-4.0 revision 'a85adea2863c'" in res_rev.output


async def test_database_downgrade_abort_and_pre_downgrade_backup(
    invoke_database, app_context, runner, monkeypatch
):
    import os
    import stat

    called: list[str] = []

    async def _fake_downgrade(db, revision):
        called.append(revision)

    monkeypatch.setattr(
        "bedrock_server_manager.cli.database.run_migrations_downgrade",
        _fake_downgrade,
    )

    # Declining confirmation aborts without calling downgrade
    aborted = await run_in_thread(
        runner.invoke,
        database,
        ["downgrade", "-r", "-1"],
        input="n\n",
        obj={"app_context": app_context},
    )
    assert aborted.exit_code != 0
    assert not called

    # Confirming with --yes creates a 0o600 SQLite backup and invokes downgrade
    result = await invoke_database("downgrade", "-r", "-1", "--yes")
    assert result.exit_code == 0, result.output
    assert "Database downgrade complete." in result.output
    assert called == ["-1"]

    backups = list(
        Path(app_context.settings.get("paths.backups")).glob(
            "db_backup_pre_downgrade_*.sqlite3"
        )
    )
    assert backups
    if os.name != "nt":
        assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
