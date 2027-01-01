"""Transactional scheduling reliability under retries, contention, edits, and restarts."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import BaseModel, Field

from bedrock_server_manager.scheduler.runner import activation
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
