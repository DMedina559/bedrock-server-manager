"""Regression tests for scheduler, world, player, backup, and retention hardening."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.api.storage import maintain_database_storage
from bedrock_server_manager.api.world import export_world, import_world
from bedrock_server_manager.backups.app import create_app_backup, restore_app_backup
from bedrock_server_manager.db.models import (
    AuditLog,
    AuthSecurityEvent,
    ExecutionGroup,
    Player,
    PlayerSession,
)
from bedrock_server_manager.db.player_name_history import (
    NAME_HISTORY_FILENAME,
    PlayerNameHistoryStore,
)
from bedrock_server_manager.db.repositories.scheduler import (
    TERMINAL_GROUP_STATUSES,
    SchedulerRepository,
)
from bedrock_server_manager.error import ServerRunningError
from bedrock_server_manager.models import (
    DatabaseMaintenanceRequest,
    ExportWorldRequest,
    ImportWorldRequest,
)
from bedrock_server_manager.scheduler.service import (
    Scheduler,
    _is_transient_scheduler_error,
)
from bedrock_server_manager.state.settings import RetentionSettings


async def test_ca01_atomic_scheduled_planning_idempotency_and_recovery(
    app_context,
) -> None:
    repo = SchedulerRepository(app_context.db, storage=app_context.storage)
    schedule_id = "sched_atomic_test"
    config = {"task": "backup", "cron": "0 * * * *", "enabled": True}
    await repo.save(schedule_id, config)

    slot = "2026-12-31T12:00:00+00:00"
    target = {
        "execution_id": "exec_1",
        "target_key": "srv1",
        "sequence_index": 0,
        "idempotency_key": "idem_1",
    }
    group1, created1 = await repo.plan_scheduled_execution_group(
        schedule_id,
        group_id="grp_1",
        slot=slot,
        trigger_type="scheduled",
        execution_mode="sequential",
        delay_seconds=0,
        max_concurrency=1,
        continue_on_failure=True,
        targets=[target],
        evaluated_at=slot,
    )
    assert created1 is True
    assert group1["group_id"] == "grp_1"

    # Schedule cursor was updated atomically in the same transaction
    state = await repo.state(schedule_id)
    assert state["last_planned_slot"] == slot
    assert state["active_group_id"] == "grp_1"

    # Re-planning the same slot is idempotent and does not create a duplicate group
    group2, created2 = await repo.plan_scheduled_execution_group(
        schedule_id,
        group_id="grp_2_duplicate",
        slot=slot,
        trigger_type="scheduled",
        execution_mode="sequential",
        delay_seconds=0,
        max_concurrency=1,
        continue_on_failure=True,
        targets=[
            {
                "execution_id": "exec_2",
                "target_key": "srv1",
                "sequence_index": 0,
                "idempotency_key": "idem_2",
            }
        ],
        evaluated_at=slot,
    )
    assert created2 is False
    assert group2["group_id"] == "grp_1"

    # Startup recovery reconciles missing last_planned_slot from persisted scheduled groups
    await repo.state(schedule_id, {})
    await repo.recover()
    recovered_state = await repo.state(schedule_id)
    assert recovered_state["last_planned_slot"] == slot


async def test_ca02_and_ca03_world_import_offline_guard_and_unique_exports(
    app_context, real_bedrock_server, tmp_path: Path, monkeypatch
) -> None:
    name = real_bedrock_server.server_name
    world_name = await real_bedrock_server.get_world_name()
    world_dir = Path(real_bedrock_server.paths.server_dir) / "worlds" / world_name
    (world_dir / "db").mkdir(parents=True, exist_ok=True)
    (world_dir / "db" / "CURRENT").write_text("MANIFEST-000001\n", encoding="utf-8")

    # CA-03: Two back-to-back exports in the same second produce distinct filenames
    export_dir = str(tmp_path / "exports")
    r1 = await export_world(
        ExportWorldRequest(server_name=name, export_dir=export_dir),
        app_context=app_context,
    )
    r2 = await export_world(
        ExportWorldRequest(server_name=name, export_dir=export_dir),
        app_context=app_context,
    )
    assert r1.status == "success" and r2.status == "success"
    assert r1.export_file is not None and r2.export_file is not None
    assert r1.export_file != r2.export_file
    assert Path(r1.export_file).name.startswith(f"{name}_{world_name}_export_")
    assert Path(r1.export_file).is_file()
    assert Path(r2.export_file).is_file()

    # CA-02: import_world with stop_start_server=False refuses if BDS is running
    monkeypatch.setattr(real_bedrock_server, "is_running", AsyncMock(return_value=True))
    with pytest.raises(ServerRunningError):
        await import_world(
            ImportWorldRequest(
                server_name=name,
                selected_file_path=r1.export_file,
                stop_start_server=False,
            ),
            app_context=app_context,
        )


async def test_ca04_and_ca05_player_backfill_protection_and_xuid_session_ownership(
    app_context,
) -> None:
    now = datetime.now(timezone.utc)
    older = now - timedelta(days=10)

    # Save verified player with newer gamertag
    await app_context.storage.save_players(
        [
            {
                "name": "UpdatedTag",
                "xuid": "2535000000000001",
                "server_name": "srv_new",
                "seen_at": now,
            }
        ]
    )

    # CA-04: Historical backfill without timestamp must NOT revert gamertag
    await app_context.storage.save_players(
        [
            {
                "name": "OriginalTag",
                "xuid": "2535000000000001",
                "server_name": "srv_old",
                "backfill_server_only": True,
            }
        ]
    )
    # Historical observation with older timestamp must also NOT revert gamertag
    await app_context.storage.save_players(
        [
            {
                "name": "AncientTag",
                "xuid": "2535000000000001",
                "server_name": "srv_old",
                "seen_at": older,
            }
        ]
    )
    players = await app_context.storage.get_all_players()
    target = next(p for p in players if p["xuid"] == "2535000000000001")
    assert target["name"] == "UpdatedTag"
    history = await app_context.storage.player_name_history.get_history(
        "2535000000000001"
    )
    assert history == []

    # CA-05: record_session_event for an unknown XUID must NOT attach to another XUID sharing a name
    async with app_context.db.session_manager() as session:
        await app_context.storage.player_repo.record_session_event(
            session,
            xuid="2535999999999999",
            name="UpdatedTag",
            server_name="srv_new",
            action="connect",
            timestamp=now,
        )
        await session.commit()

    # Original player must have zero sessions attributed from the other XUID
    async with app_context.db.session_manager() as session:
        res = await session.execute(
            Player.__table__.select().where(Player.xuid == "2535000000000001")
        )
        row = res.first()
        assert row is not None
        hist = await app_context.storage.get_player_history(int(row.id))
        assert hist["total_sessions"] == 0


async def test_ca06_and_ca07_scheduler_maintenance_statuses_and_coordination(
    app_context,
) -> None:
    repo = SchedulerRepository(app_context.db, storage=app_context.storage)
    await repo.save(
        "sched_maint", {"task": "backup", "cron": "0 * * * *", "enabled": True}
    )
    old_iso = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()

    # Seed one group for every terminal status + one active running group
    async with app_context.db.session_manager() as session:
        for idx, st in enumerate(sorted(TERMINAL_GROUP_STATUSES)):
            session.add(
                ExecutionGroup(
                    group_id=f"term_{idx}_{st}",
                    schedule_id="sched_maint",
                    slot=f"slot_{idx}",
                    trigger_type="scheduled",
                    status=st,
                    execution_mode="sequential",
                    delay_seconds=0,
                    continue_on_failure=True,
                    total_targets=0,
                    completed_targets=0,
                    failed_targets=0,
                    skipped_targets=0,
                    created_at=old_iso,
                    finished_at=old_iso,
                )
            )
        session.add(
            ExecutionGroup(
                group_id="active_running",
                schedule_id="sched_maint",
                slot="slot_active",
                trigger_type="scheduled",
                status="running",
                execution_mode="sequential",
                delay_seconds=0,
                continue_on_failure=True,
                total_targets=0,
                completed_targets=0,
                failed_targets=0,
                skipped_targets=0,
                created_at=old_iso,
                finished_at=None,
            )
        )
        await session.commit()

    preview = await maintain_database_storage(
        DatabaseMaintenanceRequest(
            dry_run=True, older_than_days=30, purge_scheduler_history=True
        ),
        app_context=app_context,
    )
    assert preview.rows_affected["execution_groups"] == len(TERMINAL_GROUP_STATUSES)

    executed = await maintain_database_storage(
        DatabaseMaintenanceRequest(
            dry_run=False, older_than_days=30, purge_scheduler_history=True
        ),
        app_context=app_context,
    )
    assert executed.rows_affected["execution_groups"] == len(TERMINAL_GROUP_STATUSES)
    # Active running group survives
    assert await repo.get_execution_group("active_running") is not None


async def test_ca08_app_backup_includes_and_restores_player_name_history(
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    cfg_dir.mkdir()
    data_dir.mkdir()
    backup_dir.mkdir()

    store = PlayerNameHistoryStore(str(data_dir))
    await store.record_renames(
        [
            {
                "xuid": "2535000000000042",
                "old_name": "OldHero",
                "new_name": "NewHero",
                "changed_at": datetime.now(timezone.utc),
            }
        ]
    )
    history_path = data_dir / NAME_HISTORY_FILENAME
    assert history_path.is_file()

    archive, _manifest = create_app_backup(
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        output_path=backup_dir / "app_backup.tar.gz",
        components={"data"},
        encrypt=False,
        offline_checker=lambda *a, **kw: (True, None),
    )
    assert Path(archive).is_file()

    # Delete history file and restore into data_dir
    history_path.unlink()
    assert not history_path.exists()

    restore_app_backup(
        archive_path=Path(archive),
        config_dir=str(cfg_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{tmp_path / 'dummy.db'}",
        components={"data"},
        offline_checker=lambda *a, **kw: (True, None),
    )
    assert history_path.is_file()
    restored = await store.get_history("2535000000000042")
    assert len(restored) == 1
    assert restored[0]["name"] == "OldHero"


async def test_ca09_scheduler_transient_error_classification_and_recovery() -> None:
    assert _is_transient_scheduler_error(OSError("disk busy")) is True
    assert _is_transient_scheduler_error(TimeoutError("db timeout")) is True
    assert _is_transient_scheduler_error(ValueError("bug")) is False
    assert _is_transient_scheduler_error(TypeError("bug")) is False

    class FlakyRepo:
        def __init__(self) -> None:
            self.recover_calls = 0
            self.list_calls = 0

        async def recover(self):
            self.recover_calls += 1
            if self.recover_calls == 1:
                raise TimeoutError("transient db blip")
            return []

        async def list(self):
            self.list_calls += 1
            return []

        async def list_active_groups(self):
            return []

    repo = FlakyRepo()
    svc = Scheduler(
        repository=repo,  # type: ignore[arg-type]
        register_builtins=False,
        poll_interval_seconds=0.05,
        readiness_check=lambda: True,
        target_enumerator=lambda: set(),
    )
    svc.start()
    try:
        # Wake the loop so backoff resolves promptly after the first transient error
        for _ in range(30):
            svc._wake.set()
            if repo.list_calls >= 1:
                break
            await asyncio.sleep(0.05)
        assert repo.recover_calls >= 2
        assert repo.list_calls >= 1
        assert svc.last_error_type is None
    finally:
        await svc.stop()


async def test_retention_settings_and_history_pruning(app_context) -> None:
    defaults = RetentionSettings()
    assert defaults.player_sessions_days == 90
    assert defaults.player_name_history_days == 365
    assert defaults.player_name_history_max_entries == 50
    assert defaults.audit_logs_days == 90
    assert defaults.scheduler_history_days == 30
    assert defaults.auth_events_days == 90

    now = datetime.now(timezone.utc)
    old = now - timedelta(days=120)

    await app_context.storage.save_players(
        [{"name": "RetentionPlayer", "xuid": "2535000000000777", "seen_at": old}]
    )
    async with app_context.db.session_manager() as session:
        res = await session.execute(
            Player.__table__.select().where(Player.xuid == "2535000000000777")
        )
        player_id = int(res.first().id)
        # One old completed session, one recent completed session, one active open session
        session.add(
            PlayerSession(
                player_id=player_id,
                server_name="srv1",
                connected_at=old - timedelta(hours=1),
                disconnected_at=old,
                duration_seconds=3600,
            )
        )
        session.add(
            PlayerSession(
                player_id=player_id,
                server_name="srv1",
                connected_at=now - timedelta(hours=2),
                disconnected_at=now - timedelta(hours=1),
                duration_seconds=3600,
            )
        )
        session.add(
            PlayerSession(
                player_id=player_id,
                server_name="srv1",
                connected_at=now - timedelta(minutes=10),
                disconnected_at=None,
            )
        )
        session.add(AuditLog(action="old_audit", timestamp=old))
        session.add(
            AuthSecurityEvent(
                id="evt_old_1",
                owner_id="user_1",
                action="login_failed",
                timestamp=int(old.timestamp()),
                details={},
            )
        )
        await session.commit()

    await app_context.storage.player_name_history.record_renames(
        [
            {
                "xuid": "2535000000000777",
                "old_name": "VeryOldName",
                "new_name": "RetentionPlayer",
                "changed_at": old,
            }
        ]
    )

    preview = await maintain_database_storage(
        DatabaseMaintenanceRequest(
            dry_run=True,
            older_than_days=30,
            purge_player_sessions=True,
            purge_player_name_history=True,
        ),
        app_context=app_context,
    )
    assert preview.rows_affected["player_sessions"] == 1
    assert preview.rows_affected["player_name_history"] == 1

    pruned = await app_context.storage.prune_retention_history(
        player_sessions_days=30,
        player_name_history_days=30,
        player_name_history_max_entries=10,
        audit_logs_days=30,
        auth_events_days=30,
    )
    assert pruned["player_sessions"] == 1
    assert pruned["player_name_history"] == 1
    assert pruned["audit_logs"] >= 1
    assert pruned["auth_security_events"] >= 1

    # Recent completed + active open sessions remain intact
    hist = await app_context.storage.get_player_history(player_id)
    assert hist["total_sessions"] == 2
    assert hist["name_history"] == []
