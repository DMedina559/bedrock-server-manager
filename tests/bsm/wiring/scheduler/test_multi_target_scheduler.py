"""Comprehensive tests for multi-target scheduler Stages 1-6."""

from __future__ import annotations

import asyncio

import pytest

from bedrock_server_manager import (
    PluginBase,
    ServerTargetModel,
    TargetModel,
    TargetOption,
    resource_ids_field,
    scheduled_task,
    target_adapter,
)
from bedrock_server_manager.models.scheduler import (
    ControlScheduleRequest,
    SaveScheduleRequest,
)
from bedrock_server_manager.plugins.sdk.version import PLUGIN_API_VERSION
from bedrock_server_manager.state.settings import ExecutionPolicy, ScheduledTask


async def _drain(service, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while service.coordinator.active_count > 0:
            await asyncio.sleep(0.01)


async def _register_servers(app_context, *names: str) -> None:
    for name in names:
        await app_context.server_service.register_or_update_server(name)
    await app_context.reload()


async def test_scheduler_http_group_retry_and_target_endpoints(
    admin_auth_client, app_context
):
    await _register_servers(app_context, "api_s1", "api_s2")
    service = app_context.scheduler

    # Target enumeration endpoint
    res = await admin_auth_client.get("/api/v1/scheduler/targets/servers")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["resource_type"] == "servers"
    assert {o["id"] for o in body["options"]} >= {"api_s1", "api_s2"}

    # Players & backup destinations adapters also enumerate cleanly
    assert (
        await admin_auth_client.get("/api/v1/scheduler/targets/players")
    ).status_code == 200
    assert (
        await admin_auth_client.get("/api/v1/scheduler/targets/backup_destinations")
    ).status_code == 200

    should_fail = True

    async def flaky(*, target: str, options: dict):
        if target == "api_s2" and should_fail:
            raise RuntimeError("temporary error")

    service.tasks.register(
        "test:flaky",
        flaky,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    save_res = await admin_auth_client.put(
        "/api/v1/scheduler/schedules/flaky-job",
        json={
            "task": "test:flaky",
            "targets": {"servers": ["api_s1", "api_s2"]},
            "execution": {"mode": "parallel", "continue_on_failure": True},
        },
    )
    assert save_res.status_code == 200, save_res.text

    run_res = await admin_auth_client.post(
        "/api/v1/scheduler/schedules/flaky-job/action", json={"action": "run_now"}
    )
    assert run_res.status_code == 200
    await service.tick_once()
    await _drain(service)

    groups_res = await admin_auth_client.get(
        "/api/v1/scheduler/schedules/flaky-job/groups"
    )
    assert groups_res.status_code == 200
    groups = groups_res.json()["groups"]
    assert len(groups) == 1
    gid = groups[0]["group_id"]
    assert groups[0]["status"] == "partial"

    detail_res = await admin_auth_client.get(f"/api/v1/scheduler/groups/{gid}")
    assert detail_res.status_code == 200
    assert len(detail_res.json()["targets"]) == 2

    should_fail = False
    retry_res = await admin_auth_client.post(f"/api/v1/scheduler/groups/{gid}/retry")
    assert retry_res.status_code == 200, retry_res.text
    await service.tick_once()
    await _drain(service)

    final_res = await admin_auth_client.get(f"/api/v1/scheduler/groups/{gid}")
    assert final_res.json()["status"] == "completed"
    assert final_res.json()["completed_targets"] == 2


async def test_plugin_custom_target_adapter_and_cleanup(app_context):
    assert PLUGIN_API_VERSION == "1.0"
    service = app_context.scheduler
    bus = app_context.events

    class ChannelTargets(TargetModel):
        channels: list[str] = resource_ids_field(
            "demo_plugin:channels", title="Channels"
        )

    delivered: list[str] = []

    class DemoPlugin(PluginBase):
        version = "1.0.0"

        @target_adapter("channels", label="Alert Channels")
        async def list_channels(self):
            return [
                TargetOption(id="ops", label="Ops"),
                TargetOption(id="dev", label="Dev"),
            ]

        @scheduled_task("notify", target_model=ChannelTargets)
        async def notify(self, *, target: dict, options: dict):
            delivered.append(target["channels"])

    import logging

    bus.activate_owner("plugin:demo_plugin")
    gen = bus.owner_generation("plugin:demo_plugin")
    plugin = DemoPlugin(
        "demo_plugin", None, logging.getLogger("demo_plugin")  # type: ignore[arg-type]
    )

    # Register via scheduler registries just as PluginManager does
    service.targets.register(
        "channels",
        plugin.list_channels,
        label="Alert Channels",
        owner="plugin:demo_plugin",
        generation=gen,
    )
    service.tasks.register(
        "notify",
        plugin.notify,
        owner="plugin:demo_plugin",
        generation=gen,
        target_model=ChannelTargets,
    )

    options_resp = await service.list_targets("demo_plugin:channels")
    assert [o.id for o in options_resp.options] == ["ops", "dev"]

    await service.save(
        SaveScheduleRequest(
            schedule_id="plugin-notify",
            configuration=ScheduledTask(
                task="demo_plugin:notify",
                targets={"channels": ["ops", "dev"]},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="plugin-notify", action="run_now")
    )
    await service.tick_once()
    await _drain(service)
    assert sorted(delivered) == ["dev", "ops"]

    # Unloading plugin revokes both task and custom target adapter
    bus.remove_owner("plugin:demo_plugin")
    assert not service.tasks.available("demo_plugin:notify")
    assert not service.targets.available("demo_plugin:channels")


async def test_execution_group_pause_resume_and_cancel_controls(
    app_context, admin_auth_client
):
    await _register_servers(app_context, "ctrl-1", "ctrl-2", "ctrl-3")
    service = app_context.scheduler
    await service.shutdown()
    started_two = asyncio.Event()
    release_two = asyncio.Event()
    executed: list[str] = []

    async def controlled_task(server_name: str, options: dict):
        executed.append(server_name)
        if server_name == "ctrl-2":
            started_two.set()
            await release_two.wait()

    service.tasks.register(
        "test:ctrl_group",
        controlled_task,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="ctrl-group-sched",
            configuration=ScheduledTask(
                task="test:ctrl_group",
                targets={"servers": ["ctrl-1", "ctrl-2", "ctrl-3"]},
                execution=ExecutionPolicy(mode="sequential"),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="ctrl-group-sched", action="run_now")
    )
    groups = await service.list_groups("ctrl-group-sched")
    gid = groups.groups[0].group_id

    # Pause before dispatch via HTTP endpoint
    pause_resp = await admin_auth_client.post(
        f"/api/v1/scheduler/groups/{gid}/action", json={"action": "pause"}
    )
    assert pause_resp.status_code == 200
    assert pause_resp.json()["status"] == "paused"

    # Startup recovery must not resume an explicitly paused group.
    await service.repository.recover()
    assert (await service.get_group(gid)).status == "paused"

    # Tick while paused does not dispatch anything
    await service.tick_once()
    await _drain(service)
    assert executed == []

    # Resume via HTTP endpoint -> ctrl-1 runs
    resume_resp = await admin_auth_client.post(
        f"/api/v1/scheduler/groups/{gid}/action", json={"action": "resume"}
    )
    assert resume_resp.status_code == 200
    assert resume_resp.json()["status"] == "pending"

    await service.tick_once()
    await _drain(service)
    assert executed == ["ctrl-1"]

    # Launch ctrl-2 (blocks) and cancel the group mid-flight
    await service.tick_once()
    await asyncio.wait_for(started_two.wait(), timeout=2.0)

    cancel_resp = await admin_auth_client.post(
        f"/api/v1/scheduler/groups/{gid}/action", json={"action": "cancel"}
    )
    assert cancel_resp.status_code == 200
    await _drain(service)

    detail = await service.get_group(gid)
    assert detail.status == "cancelled"
    by_key = {t.target_key: t.status for t in detail.targets}
    assert by_key == {
        "servers:ctrl-1": "completed",
        "servers:ctrl-2": "cancelled",
        "servers:ctrl-3": "cancelled",
    }

    # Cancelled groups can be retried in-place (completed ctrl-1 stays completed)
    release_two.set()
    retried = await service.retry_group(gid)
    assert retried.status in ("pending", "running")
    by_key_after = {t.target_key: t.status for t in retried.targets}
    assert by_key_after == {
        "servers:ctrl-1": "completed",
        "servers:ctrl-2": "pending",
        "servers:ctrl-3": "pending",
    }


async def test_legacy_plugin_scheduled_task_infers_server_target_model(app_context):
    await _register_servers(app_context, "legacy-srv")
    service = app_context.scheduler
    called_with: list[str] = []

    class LegacyPlugin(PluginBase):
        version = "1.0.0"

        @scheduled_task("legacy_srv_job")
        async def legacy_srv_job(self, server_name: str, options: dict):
            called_with.append(server_name)

        @scheduled_task("explicit_global", target_model=None)
        async def explicit_global(
            self, server_name: str = "", options: dict | None = None
        ):
            return None

    import logging

    plugin = LegacyPlugin("legacy_plug", app_context.api, logging.getLogger("test"))
    bus = app_context.events
    gen = bus.owner_generation("plugin:legacy_plug")

    for method in (plugin.legacy_srv_job, plugin.explicit_global):
        for task_cfg in getattr(method, "_scheduled_task_configs", ()):
            reg_kwargs = {
                "owner": "plugin:legacy_plug",
                "generation": gen,
            }
            if task_cfg.get("target_model_explicit", True):
                reg_kwargs["target_model"] = task_cfg.get("target_model")
            service.tasks.register(task_cfg["name"], method, **reg_kwargs)

    legacy_def = service.tasks.get_task_definition("legacy_plug:legacy_srv_job")
    assert legacy_def is not None
    assert legacy_def.target_model is ServerTargetModel

    global_def = service.tasks.get_task_definition("legacy_plug:explicit_global")
    assert global_def is not None
    assert global_def.target_model is None

    await service.save(
        SaveScheduleRequest(
            schedule_id="legacy-plug-sched",
            configuration=ScheduledTask(
                task="legacy_plug:legacy_srv_job",
                targets={"servers": ["legacy-srv"]},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="legacy-plug-sched", action="run_now")
    )
    await service.tick_once()
    await _drain(service)
    assert called_with == ["legacy-srv"]


async def test_backup_and_restore_preserves_partially_completed_execution_group(
    app_context, tmp_path
):
    import json

    from sqlalchemy import delete

    from bedrock_server_manager.db.backup import backup_database, restore_database
    from bedrock_server_manager.db.models import ExecutionGroup, TargetExecution

    await _register_servers(app_context, "br-1", "br-2")
    service = app_context.scheduler

    async def partial_task(server_name: str, options: dict):
        if server_name == "br-2":
            raise RuntimeError("boom on br-2")

    service.tasks.register(
        "test:br_partial",
        partial_task,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="br-sched",
            configuration=ScheduledTask(
                task="test:br_partial",
                targets={"servers": ["br-1", "br-2"]},
                execution=ExecutionPolicy(mode="parallel", continue_on_failure=True),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="br-sched", action="run_now")
    )
    await service.tick_once()
    await _drain(service)

    groups = await service.list_groups("br-sched")
    gid = groups.groups[0].group_id
    before = await service.get_group(gid)
    assert before.status == "partial"

    backup_file = tmp_path / "scheduler_partial_backup.json"
    await backup_database(app_context.db, str(backup_file))

    async with app_context.db.session_manager() as session:
        await session.execute(delete(TargetExecution))
        await session.execute(delete(ExecutionGroup))
        await session.commit()

    await restore_database(app_context.db, json.loads(backup_file.read_text()))

    after = await service.get_group(gid)
    assert after.status == "partial"
    assert after.task_name == "test:br_partial"
    assert after.completed_targets == 1
    assert after.failed_targets == 1
    assert {t.target_key: t.status for t in after.targets} == {
        "servers:br-1": "completed",
        "servers:br-2": "failed",
    }


async def test_adapter_timeout_retains_worker_ownership(app_context, monkeypatch):
    import threading

    from bedrock_server_manager.scheduler import targets as targets_module

    registry = app_context.scheduler.targets
    manager = app_context.plugin_manager
    owner = "plugin:slow_target"
    app_context.events.activate_owner(owner)
    release = threading.Event()
    started = threading.Event()

    def enumerate_slow():
        started.set()
        release.wait()
        return [TargetOption(id="one", label="one")]

    monkeypatch.setattr(targets_module, "_ADAPTER_TIMEOUT_SECONDS", 0.1)
    registry.register(
        "resources",
        enumerate_slow,
        owner=owner,
        generation=app_context.events.owner_generation(owner),
    )
    try:
        with pytest.raises(TimeoutError):
            await registry.enumerate("slow_target:resources")
        assert started.is_set()
        tasks = list(manager.plugin_tasks["slow_target"])
        assert len(tasks) == 1 and not tasks[0].done()
    finally:
        release.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert not manager.plugin_tasks["slow_target"]
