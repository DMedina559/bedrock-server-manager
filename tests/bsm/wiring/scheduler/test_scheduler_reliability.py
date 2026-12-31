"""Transactional scheduling reliability under retries, contention, edits, and restarts."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import BaseModel, Field

from bedrock_server_manager.models.scheduler import ControlScheduleRequest
from bedrock_server_manager.scheduler.engine import occurrences
from bedrock_server_manager.scheduler.runner import (
    DeferredRun,
    activation,
    has_active_lease,
)
from bedrock_server_manager.scheduler.targets import ServerTargetModel
from bedrock_server_manager.state.settings import ScheduledTask

START = datetime(2026, 10, 26, 2, 59, tzinfo=timezone.utc)


async def _drain(service, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while service.coordinator.active_count > 0:
            await asyncio.sleep(0.01)


async def setup_job(context, server, monkeypatch, **extra):
    service = context.scheduler
    defaults = dict(
        task="backup:verify",
        targets={"servers": [server.server_name]},
        time="03:00",
        catch_up=False,
    )
    defaults.update(extra)
    config = ScheduledTask(**defaults).model_dump()
    monkeypatch.setattr(
        service.repository, "_activation", lambda cfg: activation(cfg, START)
    )
    await service.repository.save("job", config)
    return service, config


async def test_retry_is_independent_from_catch_up_policy(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    execute = AsyncMock(side_effect=[RuntimeError(), None])
    service.tasks.register(
        "test:retry_indep",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:retry_indep",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    await service.tick_once(now=START + timedelta(seconds=90))
    await _drain(service)
    assert execute.await_count == 1
    groups = await service.repository.list_execution_groups("job")
    group = await service.repository.get_execution_group(groups[0]["group_id"])
    retry_at = datetime.fromisoformat(group["targets"][0]["next_retry_at"])
    await service.tick_once(now=retry_at + timedelta(seconds=5))
    await _drain(service)
    assert execute.await_count == 2
    groups = await service.repository.list_execution_groups("job")
    assert groups[0]["status"] == "completed"


async def test_first_poll_after_due_time_uses_save_activation(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    execute = AsyncMock()
    service.tasks.register(
        "test:first_poll",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:first_poll",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    await service.tick_once(now=START + timedelta(seconds=65))
    await _drain(service)
    assert execute.await_count == 1


async def test_stale_definition_does_not_run_after_pause(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    execute = AsyncMock()
    service.tasks.register(
        "test:stale_pause",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:stale_pause",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    await service.repository.save("job", dict(config, enabled=False))
    await service.tick_once(now=START + timedelta(minutes=2))
    await _drain(service)
    execute.assert_not_called()


async def test_concurrent_claims_execute_once(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def execute(**kwargs):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()

    service.tasks.register(
        "test:concurrent_once",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:concurrent_once",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)

    await service.tick_once(now=START + timedelta(minutes=2))
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await service.tick_once(now=START + timedelta(minutes=2))
        assert calls == 1
    finally:
        release.set()
    await _drain(service)
    assert calls == 1


async def test_deferral_does_not_consume_attempts(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    execute = AsyncMock(side_effect=DeferredRun())
    service.tasks.register(
        "test:defer_attempts",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:defer_attempts",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    await service.tick_once(now=START + timedelta(minutes=2))
    await _drain(service)
    groups = await service.repository.list_execution_groups("job")
    group = await service.repository.get_execution_group(groups[0]["group_id"])
    assert group["targets"][0]["status"] == "deferred"
    assert group["targets"][0]["attempts"] == 0


async def test_plugin_job_ignores_broken_backup_catalog_and_validates_options(
    app_context, populated_server, monkeypatch
):
    class Options(BaseModel):
        count: int = Field(default=1, ge=1)

    bus = app_context.events
    bus.activate_owner("plugin:example")
    handler = AsyncMock()
    defn = app_context.scheduler.tasks.register(
        "example:job",
        handler,
        owner="plugin:example",
        generation=bus.owner_generation("plugin:example"),
        options_model=Options,
        target_model=ServerTargetModel,
        with_context=True,
        requires_server_lock=False,
    )
    monkeypatch.setattr(
        populated_server.backups.catalog,
        "load",
        Mock(side_effect=AssertionError("No backup catalog")),
    )
    await app_context.scheduler._execute_target_unit(
        {"group_id": "g1", "schedule_id": "job", "slot": "stable-slot"},
        {
            "execution_id": "e1",
            "target_key": f"servers:{populated_server.server_name}",
            "target_payload": {"servers": populated_server.server_name},
            "idempotency_key": f"stable-slot:servers:{populated_server.server_name}",
            "attempts": 2,
            "retry_count": 0,
        },
        {"task": "example:job", "options": {"count": 2}},
        defn,
    )
    assert (
        handler.await_args.kwargs["execution_context"]["idempotency_key"]
        == f"stable-slot:servers:{populated_server.server_name}"
    )
    assert handler.await_args.kwargs["execution_context"]["attempt"] == 2


async def test_controls_reject_stale_revision_and_queue_manual_run(
    app_context, populated_server, monkeypatch
):
    from bedrock_server_manager.error import UserInputError

    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    with pytest.raises(UserInputError):
        await service.control(
            ControlScheduleRequest(schedule_id="job", action="pause", revision="stale")
        )
    await service.control(ControlScheduleRequest(schedule_id="job", action="run_now"))
    groups = await service.repository.list_execution_groups("job")
    assert len(groups) == 1
    assert groups[0]["trigger_type"] == "manual"
    assert groups[0]["slot"].startswith("manual:")


async def test_completed_attempt_reconciles_before_replaying_effect(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    execute = AsyncMock()
    service.tasks.register(
        "test:reconcile_skip",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:reconcile_skip",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    from bedrock_server_manager.scheduler.engine import signature

    stored_config = (await service.configurations())["job"][0]
    slot = (
        "schedule:job:"
        + signature(stored_config)
        + ":"
        + (START + timedelta(minutes=1)).isoformat()
    )
    await service.repository.create_execution_group(
        "job",
        group_id="a" * 32,
        slot=slot,
        trigger_type="scheduled",
        execution_mode="parallel",
        delay_seconds=0,
        max_concurrency=None,
        continue_on_failure=True,
        targets=[],
        status="completed",
    )
    await service.repository.state("job", {"completed_slots": [slot]})
    await service.tick_once(now=START + timedelta(minutes=2))
    await _drain(service)
    execute.assert_not_called()


async def test_pause_during_execution_retains_new_cursor(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    config = ScheduledTask(
        task="test:pause_during",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()

    async def execute(**kwargs):
        await service.repository.save("job", dict(config, enabled=False))

    service.tasks.register(
        "test:pause_during",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.repository.save("job", config)
    await service.tick_once(now=START + timedelta(minutes=2))
    await _drain(service)
    state = await service.repository.state("job")
    assert state["status"] == "disabled" and "lease" not in state


@pytest.mark.parametrize(
    "day,time,hour", [("2026-03-08", "02:30", 10), ("2026-11-01", "01:30", 8)]
)
def test_dst_gap_and_fold_have_explicit_first_occurrence(day, time, hour):
    config = ScheduledTask(
        task="backup:verify",
        targets={"servers": ["test"]},
        timezone="America/Los_Angeles",
        time=time,
    ).model_dump()
    moment = datetime.fromisoformat(day + "T12:00:00+00:00")
    slots = occurrences(config, moment)
    assert all(a < b for a, b in zip(slots, slots[1:]))
    matches = [slot for slot in slots if slot.date() == moment.date()]
    assert len(matches) == 1 and matches[0].hour == hour and matches[0].minute == 30


async def test_equal_definitions_have_distinct_schedule_slots(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    calls = []

    async def execute(**kwargs):
        calls.append(kwargs["execution_context"]["slot"])

    service.tasks.register(
        "test:distinct_slots",
        execute,
        target_model=ServerTargetModel,
        with_context=True,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:distinct_slots",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("job", config)
    await service.repository.save("other", config)

    await service.tick_once(now=START + timedelta(minutes=2))
    await _drain(service)
    assert len(calls) == len(set(calls)) == 2


async def test_plugin_timeout_releases_lock(app_context, populated_server):
    service = app_context.scheduler
    bus = app_context.events
    bus.activate_owner("plugin:timeout")

    async def handler(**kwargs):
        await asyncio.sleep(10)

    defn = service.tasks.register(
        "timeout:job",
        handler,
        owner="plugin:timeout",
        generation=bus.owner_generation("plugin:timeout"),
        target_model=ServerTargetModel,
        timeout_seconds=1,
        requires_server_lock=True,
    )
    with pytest.raises(TimeoutError):
        await service._execute_target_unit(
            {"group_id": "g1", "schedule_id": "job", "slot": "slot"},
            {
                "execution_id": "e1",
                "target_key": f"servers:{populated_server.server_name}",
                "target_payload": {"servers": populated_server.server_name},
                "idempotency_key": f"slot:servers:{populated_server.server_name}",
                "attempts": 1,
                "retry_count": 0,
            },
            {"task": "timeout:job", "options": {}},
            defn,
        )
    assert not populated_server.operation_lock.locked()


async def test_control_endpoint_is_admin_only_and_exposes_revision(
    admin_auth_client, auth_client, app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    path = "/api/v1/scheduler/schedules/job/action"
    assert (await auth_client.post(path, json={"action": "pause"})).status_code == 403
    listed = (await admin_auth_client.get("/api/v1/scheduler/schedules")).json()
    revision = listed["schedules"][0]["revision"]
    result = await admin_auth_client.post(
        path, json={"action": "pause", "revision": revision}
    )
    assert result.status_code == 200, result.text
    assert not (await service.configurations())["job"][0]["enabled"]


async def test_missing_timezone_remains_visible_in_schedule_listing(
    app_context, populated_server, monkeypatch
):
    from zoneinfo import ZoneInfoNotFoundError

    import bedrock_server_manager.scheduler.service as module

    service, _ = await setup_job(app_context, populated_server, monkeypatch)

    def missing(*args):
        raise ZoneInfoNotFoundError("UTC")

    monkeypatch.setattr(module, "occurrences", missing)
    listed = await service.snapshot()
    assert listed.schedules[0].configuration.timezone == "UTC"
    assert not listed.schedules[0].available


async def test_intentionally_skipped_run_does_not_count_as_failure(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    await service.repository.state(
        "job", {"status": "skipped", "blocked_reason": "missed_occurrence"}
    )
    assert (await service.diagnostic_snapshot()).values["failed"] == 0


@pytest.mark.parametrize("catch_up,expected", [(True, True), (False, False)])
async def test_forecast_includes_eligible_catch_up_before_first_claim(
    app_context, populated_server, monkeypatch, catch_up, expected
):
    service, _ = await setup_job(
        app_context, populated_server, monkeypatch, catch_up=catch_up
    )
    execute = AsyncMock()
    service.tasks.register(
        "test:catch_up_check",
        execute,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    config = ScheduledTask(
        task="test:catch_up_check",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        timezone="UTC",
        catch_up=catch_up,
    ).model_dump()
    await service.repository.save("job", config)
    await service.tick_once(now=START + timedelta(hours=1))
    await _drain(service)
    assert bool(execute.await_count) is expected


async def test_failed_manual_run_does_not_auto_retry_or_block_schedule(
    app_context, populated_server, monkeypatch
):
    service, _ = await setup_job(app_context, populated_server, monkeypatch)
    calls = 0

    async def failing_handler(*, target=None, options=None):
        nonlocal calls
        calls += 1
        raise RuntimeError("manual failure")

    service.tasks.register(
        "test:fail_manual",
        failing_handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    cfg = ScheduledTask(
        task="test:fail_manual",
        targets={"servers": [populated_server.server_name]},
        time="03:00",
        catch_up=False,
    ).model_dump()
    await service.repository.save("fail-manual", cfg)
    await service.control(
        ControlScheduleRequest(schedule_id="fail-manual", action="run_now")
    )
    await service.tick_once(now=START - timedelta(minutes=10))
    await _drain(service)
    assert calls == 1

    groups = await service.repository.list_execution_groups("fail-manual")
    assert groups[0]["status"] == "failed"

    # Subsequent tick before scheduled time does NOT auto-retry manual failure
    await service.tick_once(now=START - timedelta(minutes=5))
    await _drain(service)
    assert calls == 1


async def test_naive_lease_timestamps_do_not_raise():
    assert has_active_lease({"lease": "l1", "lease_expires_at": "2099-01-01T00:00:00"})
    assert has_active_lease({"lease": "l1", "lease_expires_at": 12345})
