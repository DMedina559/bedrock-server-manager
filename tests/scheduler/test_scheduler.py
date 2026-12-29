"""Database scheduling, opt-in verification, targetless tasks, and execution groups."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from bedrock_server_manager.models.scheduler import SaveScheduleRequest
from bedrock_server_manager.scheduler.runner import activation
from bedrock_server_manager.scheduler.targets import ServerTargetModel
from bedrock_server_manager.state.settings import BackupSettings, ScheduledTask


async def _drain_coordinator(service, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while service.coordinator.active_count > 0:
            await asyncio.sleep(0.01)


def test_verification_is_opt_in():
    settings = BackupSettings()
    assert not settings.verify_after_create
    assert settings.verification_interval_hours == 0
    assert settings.recovery_drill_interval_hours == 0
    assert (
        BackupSettings(verification_interval_hours=168).verification_interval_hours
        == 168
    )


async def test_capture_does_not_unpack_until_requested(populated_server, monkeypatch):
    backups = populated_server.backups
    original = backups.unpack_snapshot
    unpack = Mock(wraps=original)
    monkeypatch.setattr(backups, "unpack_snapshot", unpack)
    snapshot = await backups.create_snapshot()
    assert snapshot.verification.status == "unverified"
    unpack.assert_not_called()
    await populated_server.settings.set("backups.verify_after_create", True)
    verified = await backups.create_snapshot()
    assert verified.verification.status == "verified"
    assert unpack.call_count == 1


async def test_scheduler_persists_runs_and_restarts(
    app_context, populated_server, monkeypatch
):
    service = app_context.scheduler
    moment = datetime(2026, 1, 1, 2, tzinfo=timezone.utc)
    monkeypatch.setattr(
        service.repository, "_activation", lambda config: activation(config, moment)
    )
    config = ScheduledTask(
        task="backup:verify",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
    )
    await service.save(
        SaveScheduleRequest(schedule_id="weekly-check", configuration=config)
    )
    rows = (await service.snapshot()).schedules
    assert len(rows) == 1 and rows[0].available
    assert rows[0].configuration.task == "backup:verify"

    await service.tick_once(now=moment)
    await _drain_coordinator(service)
    assert await service.repository.list_execution_groups("weekly-check") == []

    await service.tick_once(now=moment + timedelta(hours=1))
    await _drain_coordinator(service)
    groups = await service.repository.list_execution_groups("weekly-check")
    assert len(groups) == 1
    assert groups[0]["status"] == "completed"

    # Re-evaluating the same slot does not create a duplicate group
    await service.tick_once(now=moment + timedelta(hours=2))
    await _drain_coordinator(service)
    groups = await service.repository.list_execution_groups("weekly-check")
    assert len(groups) == 1

    from bedrock_server_manager.scheduler.service import Scheduler

    restarted = Scheduler(app_context)
    assert (await restarted.snapshot()).schedules[0].last_status == "completed"


async def test_legacy_backup_schedules_setting_is_retired(
    app_context, populated_server
):
    from bedrock_server_manager.state.settings import SettingsState

    loaded = SettingsState.from_dict(
        {"backups": {"schedules": {populated_server.server_name: {"time": "04:00"}}}}
    )
    assert "schedules" not in loaded.to_dict()["backups"]
    service = app_context.scheduler
    assert not (await service.snapshot()).schedules


async def test_scheduler_endpoints_are_admin_only(
    admin_auth_client, auth_client, unauth_client, populated_server
):
    path = "/api/v1/scheduler/schedules"
    assert (await unauth_client.get(path)).status_code == 401
    assert (await auth_client.get(path)).status_code == 403
    config = {
        "task": "backup:verify",
        "targets": {"servers": [populated_server.server_name]},
        "enabled": False,
    }
    result = await admin_auth_client.put(path + "/weekly", json=config)
    assert result.status_code == 200, result.text
    result = await admin_auth_client.get(path)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["schedules"][0]["configuration"]["task"] == "backup:verify"
    assert (await admin_auth_client.delete(path + "/weekly")).status_code == 200


async def test_plugin_registration_is_namespaced_and_revoked(
    app_context, populated_server
):
    service = app_context.scheduler
    bus = app_context.events
    bus.activate_owner("plugin:example")
    callback = AsyncMock()
    with pytest.raises(ValueError):
        service.tasks.register(
            "other:task",
            callback,
            owner="plugin:example",
            generation=bus.owner_generation("plugin:example"),
        )
    service.tasks.register(
        "example:task",
        callback,
        owner="plugin:example",
        generation=bus.owner_generation("plugin:example"),
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    assert service.tasks.available("example:task")
    defn = service.tasks.get_task_definition("example:task")
    assert defn is not None
    await service._execute_target_unit(
        {"group_id": "g1", "schedule_id": "s1", "slot": "slot"},
        {
            "execution_id": "e1",
            "target_key": f"servers:{populated_server.server_name}",
            "target_payload": {"servers": populated_server.server_name},
            "idempotency_key": f"slot:servers:{populated_server.server_name}",
            "attempts": 1,
            "retry_count": 0,
        },
        {"task": "example:task", "options": {"x": 1}},
        defn,
    )
    callback.assert_awaited_once_with(
        target=populated_server.server_name,
        server_name=populated_server.server_name,
        options={"x": 1},
    )
    bus.remove_owner("plugin:example")
    assert not service.tasks.available("example:task")


async def test_scheduler_shutdown_recovers_interrupted_attempts(
    app_context, populated_server
):
    service = app_context.scheduler
    config = ScheduledTask(
        task="backup:create", targets={"servers": [populated_server.server_name]}
    )
    await service.save(SaveScheduleRequest(schedule_id="nightly", configuration=config))
    await service.repository.create_execution_group(
        "nightly",
        group_id="g" * 32,
        slot="slot",
        trigger_type="scheduled",
        execution_mode="parallel",
        delay_seconds=0,
        max_concurrency=None,
        continue_on_failure=True,
        targets=[
            {
                "execution_id": "a" * 32,
                "target_key": f"servers:{populated_server.server_name}",
                "target_payload": {"servers": populated_server.server_name},
                "sequence_index": 0,
                "status": "running",
                "attempts": 1,
                "lease": "stale-lease",
                "idempotency_key": f"slot:servers:{populated_server.server_name}",
            }
        ],
        status="running",
    )
    interrupted = await service.repository.recover()
    assert len(interrupted) == 1
    assert interrupted[0]["status"] == "interrupted"
    group = await service.repository.get_execution_group("g" * 32)
    assert group is not None
    assert group["targets"][0]["status"] == "interrupted"
    assert group["targets"][0]["lease"] is None


async def test_restore_validation_is_mandatory_for_unverified_archives(
    populated_server,
):
    server = populated_server
    snapshot = await server.backups.create_snapshot()
    assert snapshot.verification.status == "unverified"
    path = server.backups.resolve_backup(snapshot.backup_id)
    path.write_bytes(b"damaged archive")
    from bedrock_server_manager.error import BackupRestoreError

    with pytest.raises(BackupRestoreError):
        await server.backups.plan_restore(snapshot.backup_id, ["world"])


async def test_delete_respects_pins_and_removes_only_local_archive(populated_server):
    from bedrock_server_manager.error import BackupRestoreError

    backups = populated_server.backups
    snapshot = await backups.create_snapshot()
    await backups.pin_snapshot(snapshot.backup_id, True)
    with pytest.raises(BackupRestoreError):
        await backups.delete_snapshot(snapshot.backup_id)
    await backups.pin_snapshot(snapshot.backup_id, False)
    await backups.delete_snapshot(snapshot.backup_id)
    assert not await backups.list_snapshots()


async def test_run_history_is_bounded(app_context, populated_server):
    service = app_context.scheduler
    await service.save(
        SaveScheduleRequest(
            schedule_id="bounded",
            configuration=ScheduledTask(
                task="backup:verify",
                targets={"servers": [populated_server.server_name]},
            ),
        )
    )
    for index in range(105):
        await service.repository.create_execution_group(
            "bounded",
            group_id=f"{index:032d}",
            slot=f"slot-{index}",
            trigger_type="scheduled",
            execution_mode="parallel",
            delay_seconds=0,
            max_concurrency=None,
            continue_on_failure=True,
            targets=[
                {
                    "execution_id": f"e{index:031d}",
                    "target_key": f"servers:{populated_server.server_name}",
                    "target_payload": {"servers": populated_server.server_name},
                    "sequence_index": 0,
                    "status": "completed",
                    "attempts": 1,
                    "idempotency_key": f"slot-{index}:servers:{populated_server.server_name}",
                }
            ],
            status="completed",
        )
    assert (
        len(await service.repository.list_execution_groups("bounded", limit=200)) == 100
    )
    assert len((await service.snapshot()).schedules[0].recent_groups) == 10


async def test_verification_job_continues_after_a_corrupt_archive(
    app_context, populated_server, monkeypatch
):
    from types import SimpleNamespace

    backups = populated_server.backups
    listed = [
        SimpleNamespace(
            backup_id=name,
            verification=SimpleNamespace(
                status="failed", verified_at=datetime.now(timezone.utc).isoformat()
            ),
        )
        for name in ("bad", "good")
    ]
    monkeypatch.setattr(backups, "list_snapshots", AsyncMock(return_value=listed))
    verify = AsyncMock(side_effect=[RuntimeError("private failure"), None])
    monkeypatch.setattr(backups, "verify_snapshot", verify)
    defn = app_context.scheduler.tasks.get_task_definition("backup:verify")
    assert defn is not None
    with pytest.raises(RuntimeError, match="Some scheduled"):
        await app_context.scheduler._execute_target_unit(
            {"group_id": "g1", "schedule_id": "s1", "slot": "slot"},
            {
                "execution_id": "e1",
                "target_key": f"servers:{populated_server.server_name}",
                "target_payload": {"servers": populated_server.server_name},
                "idempotency_key": f"slot:servers:{populated_server.server_name}",
                "attempts": 1,
                "retry_count": 0,
            },
            {"task": "backup:verify", "options": {}},
            defn,
        )
    assert verify.await_count == 2


async def test_save_complete_browser_backup_schedule(
    admin_auth_client, populated_server
):
    legacy = await admin_auth_client.put(
        "/api/v1/scheduler/schedules/backup-legacy",
        json={
            "task": "backup",
            "targets": {"servers": [populated_server.server_name]},
            "enabled": True,
            "time": "03:00",
            "timezone": "UTC",
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "catch_up": False,
            "options": {},
        },
    )
    assert legacy.status_code == 422
    response = await admin_auth_client.put(
        "/api/v1/scheduler/schedules/backup-test",
        json={
            "task": "backup:create",
            "targets": {"servers": [populated_server.server_name]},
            "enabled": True,
            "time": "03:00",
            "timezone": "UTC",
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "catch_up": False,
            "execution": {
                "mode": "parallel",
                "delay_seconds": 0,
                "continue_on_failure": True,
                "overlap_policy": "skip",
            },
            "options": {},
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("zone", ["UTC", "Etc/UTC"])
async def test_browser_schedule_works_without_iana_database(
    admin_auth_client, populated_server, monkeypatch, zone
):
    from zoneinfo import ZoneInfoNotFoundError

    from bedrock_server_manager.foundation import timezones
    from bedrock_server_manager.scheduler.engine import occurrences

    def unavailable(name):
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(timezones, "ZoneInfo", unavailable)
    timezones.resolve_timezone.cache_clear()
    try:
        payload = {
            "task": "backup:create",
            "targets": {"servers": [populated_server.server_name]},
            "enabled": False,
            "time": "03:00",
            "timezone": zone,
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "catch_up": False,
            "options": {},
        }
        response = await admin_auth_client.put(
            "/api/v1/scheduler/schedules/backup-test", json=payload
        )
        assert response.status_code == 200, response.text
        moment = datetime(2026, 10, 26, tzinfo=timezone.utc)
        assert occurrences(payload, moment)
        listed = await admin_auth_client.get("/api/v1/scheduler/schedules")
        assert listed.status_code == 200, listed.text
        assert listed.json()["schedules"][0]["configuration"]["timezone"] == zone
        from bedrock_server_manager.state.settings import BackupSchedule

        with pytest.raises(ValueError):
            BackupSchedule(timezone="Invalid/Region")
    finally:
        monkeypatch.undo()
        timezones.resolve_timezone.cache_clear()


async def test_scheduler_writes_publish_committed_state_and_storage_metrics(
    app_context, populated_server
):
    service = app_context.scheduler
    before = app_context.storage.diagnostic_snapshot().successes
    await service.save(
        SaveScheduleRequest(
            schedule_id="state-test",
            configuration=ScheduledTask(
                task="backup:create",
                targets={"servers": [populated_server.server_name]},
            ),
        )
    )
    assert app_context.state.scheduler.count == 1
    assert app_context.storage.diagnostic_snapshot().successes > before
    copied = app_context.state.scheduler.records
    copied["state-test"][0]["task"] = "verify"
    assert (
        app_context.state.scheduler.records["state-test"][0]["task"] == "backup:create"
    )
    await service.delete("state-test")
    assert app_context.state.scheduler.count == 0


async def test_scheduler_rollback_keeps_committed_state(
    app_context, populated_server, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession

    from bedrock_server_manager.error import StorageError

    service = app_context.scheduler
    before = app_context.state.scheduler.records
    with monkeypatch.context() as patch:
        patch.setattr(
            AsyncSession, "commit", AsyncMock(side_effect=OSError("private db failure"))
        )
        with pytest.raises(StorageError):
            await service.save(
                SaveScheduleRequest(
                    schedule_id="failed",
                    configuration=ScheduledTask(
                        task="backup:create",
                        targets={"servers": [populated_server.server_name]},
                    ),
                )
            )
    assert app_context.state.scheduler.records == before
    assert app_context.storage.diagnostic_snapshot().failures > 0


async def test_scheduler_diagnostics_are_side_effect_free_and_report_loop(
    app_context, populated_server, monkeypatch
):
    from bedrock_server_manager.diagnostics.health import evaluate_health
    from bedrock_server_manager.diagnostics.models import DiagnosticOptions

    service = app_context.scheduler
    monkeypatch.setattr(
        service,
        "snapshot",
        AsyncMock(
            side_effect=AssertionError(
                "Diagnostics must not migrate or query schedule history"
            )
        ),
    )
    data = await service.diagnostic_snapshot()
    assert data.kind == "plugin_values" and not data.values["running"]
    assert evaluate_health(data, DiagnosticOptions())[0] == "degraded"
    assert not service.check_health()


def test_pacific_schedule_observes_daylight_saving():
    from bedrock_server_manager.scheduler.engine import occurrences

    config = ScheduledTask(
        task="backup:create",
        targets={"servers": ["test"]},
        time="14:42",
        timezone="America/Los_Angeles",
    ).model_dump()
    winter = datetime(2026, 1, 1, tzinfo=timezone.utc)
    summer = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert {slot.hour for slot in occurrences(config, winter)} == {22}
    assert {slot.hour for slot in occurrences(config, summer)} == {21}


def test_named_timezone_uses_portable_tzdata_when_system_lookup_fails(monkeypatch):
    from zoneinfo import ZoneInfoNotFoundError

    from bedrock_server_manager.foundation import timezones

    def missing(name):
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(timezones, "ZoneInfo", missing)
    timezones.resolve_timezone.cache_clear()
    zone = timezones.resolve_timezone("America/Los_Angeles")
    assert datetime(2026, 1, 1, tzinfo=zone).utcoffset() == timedelta(hours=-8)
    assert datetime(2026, 7, 1, tzinfo=zone).utcoffset() == timedelta(hours=-7)


async def test_diagnostic_history_links_scheduled_runs(
    app_context, populated_server, monkeypatch
):
    from bedrock_server_manager.models.scheduler import ControlScheduleRequest

    service = app_context.scheduler
    config = ScheduledTask(
        task="backup:verify",
        targets={"servers": [populated_server.server_name]},
    )
    await service.save(
        SaveScheduleRequest(schedule_id="trace-job", configuration=config)
    )
    diagnostics = app_context.diagnostics
    record = Mock(wraps=diagnostics.record)
    monkeypatch.setattr(diagnostics, "record", record)

    await service.control(
        ControlScheduleRequest(schedule_id="trace-job", action="run_now")
    )
    await service.tick_once()
    await _drain_coordinator(service)

    groups = await service.repository.list_execution_groups("trace-job")
    assert len(groups) == 1
    assert groups[0]["status"] == "completed"
    call = next(call for call in record.call_args_list if call.args[0] == "scheduler")
    assert call.kwargs["operation_id"]
    assert (
        app_context.state.scheduler.records["trace-job"][0]["task"] == "backup:verify"
    )


async def test_new_schedules_inherit_application_timezone_without_moving_saved_jobs(
    app_context, populated_server
):
    service = app_context.scheduler
    await app_context.settings.set("general.timezone", "America/Los_Angeles")
    await app_context.reload()
    assert app_context.settings.get("general.timezone") == "America/Los_Angeles"

    def request(name, **extra):
        return SaveScheduleRequest(
            schedule_id=name,
            configuration=ScheduledTask(
                task="backup:create",
                targets={"servers": [populated_server.server_name]},
                **extra,
            ),
        )

    await service.save(request("local"))
    await service.save(request("explicit", timezone="UTC"))
    await app_context.settings.set("general.timezone", "America/New_York")
    await service.save(request("local", time="04:00"))
    rows = {name: config for name, config, *_ in await service.repository.list()}
    assert rows["local"]["timezone"] == "America/Los_Angeles"
    assert rows["local"]["time"] == "04:00"
    assert rows["explicit"]["timezone"] == "UTC"
    await service.save(request("new"))
    assert (await service.configurations())["new"][0]["timezone"] == "America/New_York"


async def test_builtin_tasks_registered_via_unified_registry_with_schemas(
    app_context, populated_server
):
    from bedrock_server_manager.error import UserInputError
    from bedrock_server_manager.models.scheduler import ControlScheduleRequest
    from bedrock_server_manager.scheduler import TaskDefinition

    service = app_context.scheduler
    expected_builtins = {
        "backup:create",
        "backup:verify",
        "backup:prune",
        "server:start",
        "server:stop",
        "server:restart",
        "server:update",
        "server:send_command",
        "world:export",
        "world:reset",
        "player:scan",
        "system:prune_downloads",
        "system:sync_marketplace_sources",
    }
    assert expected_builtins.issubset(service._handlers.keys())
    for task_name in expected_builtins:
        defn = service._handlers[task_name]
        assert isinstance(defn, TaskDefinition)
        assert defn.owner == "application"
        assert defn.options_model is not None

    snap = await service.snapshot()
    assert expected_builtins.issubset(set(snap.task_types))
    assert expected_builtins.issubset(set(snap.task_definitions.keys()))
    assert snap.task_definitions["system:prune_downloads"]["target_schema"] is None
    assert snap.task_definitions["player:scan"]["target_schema"] is None
    assert (
        snap.task_definitions["system:sync_marketplace_sources"]["target_schema"]
        is None
    )
    assert snap.task_definitions["backup:create"]["target_resources"] == {
        "servers": "servers"
    }
    assert (
        "command"
        in snap.task_definitions["server:send_command"]["options_schema"]["properties"]
    )

    await service.save(
        SaveScheduleRequest(
            schedule_id="canonical-backup",
            configuration=ScheduledTask(
                task="backup:create",
                targets={"servers": [populated_server.server_name]},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="canonical-backup", action="run_now")
    )
    await service.tick_once()
    await _drain_coordinator(service)
    snapshots = await populated_server.backups.list_snapshots()
    assert len(snapshots) == 1 and snapshots[0].purpose == "scheduled"

    # Targetless tasks run cleanly with targets=None
    await service.save(
        SaveScheduleRequest(
            schedule_id="downloads-prune",
            configuration=ScheduledTask(
                task="system:prune_downloads",
                targets=None,
                options={"keep_count": 2},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="downloads-prune", action="run_now")
    )
    await service.tick_once()
    await _drain_coordinator(service)
    groups = await service.repository.list_execution_groups("downloads-prune")
    assert groups[0]["status"] == "completed"

    await service.save(
        SaveScheduleRequest(
            schedule_id="player-scan",
            configuration=ScheduledTask(task="player:scan", targets=None),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="player-scan", action="run_now")
    )
    await service.tick_once()
    await _drain_coordinator(service)
    assert (await service.repository.list_execution_groups("player-scan"))[0][
        "status"
    ] == "completed"

    with pytest.raises(UserInputError):
        await service.save(
            SaveScheduleRequest(
                schedule_id="bad-cmd",
                configuration=ScheduledTask(
                    task="server:send_command",
                    targets={"servers": [populated_server.server_name]},
                    options={"unknown_field": 1},
                ),
            )
        )


async def test_api_task_handler_handles_global_requests_lock_contention_and_error_detail(
    app_context, populated_server
):
    from types import SimpleNamespace

    from pydantic import BaseModel

    from bedrock_server_manager.scheduler.runner import DeferredRun

    service = app_context.scheduler
    assert service._handlers["backup:create"].timeout_seconds is None
    assert service._handlers["server:start"].timeout_seconds == 300

    class GlobalRequest(BaseModel):
        tag: str = "daily"

    seen_payloads = []

    async def global_api(request: GlobalRequest):
        seen_payloads.append(dict(request))
        return SimpleNamespace(status="success", message="ok")

    defn_global = service.tasks.register_api_task(
        "system:global_test",
        global_api,
        owner="application",
        timeout_seconds=None,
        requires_server_lock=False,
    )
    assert defn_global.target_model is None
    await service._execute_target_unit(
        {"group_id": "g1", "schedule_id": "s1", "slot": "slot-global"},
        {
            "execution_id": "e1",
            "target_key": "global",
            "target_payload": None,
            "idempotency_key": "slot-global:global",
            "attempts": 1,
            "retry_count": 0,
        },
        {"task": "system:global_test", "options": {"tag": "nightly"}},
        defn_global,
    )
    assert seen_payloads == [{"tag": "nightly"}]

    async def skipped_busy_api(request: GlobalRequest):
        return SimpleNamespace(
            status="skipped", message="Backup/restore operation already in progress."
        )

    defn_busy = service.tasks.register_api_task(
        "system:busy_test",
        skipped_busy_api,
        owner="application",
        requires_server_lock=False,
    )
    with pytest.raises(DeferredRun, match="yielded to active server operation"):
        await service._execute_target_unit(
            {"group_id": "g2", "schedule_id": "s2", "slot": "slot-busy"},
            {
                "execution_id": "e2",
                "target_key": "global",
                "target_payload": None,
                "idempotency_key": "slot-busy:global",
                "attempts": 1,
                "retry_count": 0,
            },
            {"task": "system:busy_test", "options": {}},
            defn_busy,
        )

    async def failed_api(request: GlobalRequest):
        return SimpleNamespace(status="error", message="Disk quota exceeded")

    defn_fail = service.tasks.register_api_task(
        "system:fail_test",
        failed_api,
        owner="application",
        requires_server_lock=False,
    )
    with pytest.raises(RuntimeError, match="Disk quota exceeded"):
        await service._execute_target_unit(
            {"group_id": "g3", "schedule_id": "s3", "slot": "slot-fail"},
            {
                "execution_id": "e3",
                "target_key": "global",
                "target_payload": None,
                "idempotency_key": "slot-fail:global",
                "attempts": 1,
                "retry_count": 0,
            },
            {"task": "system:fail_test", "options": {}},
            defn_fail,
        )
