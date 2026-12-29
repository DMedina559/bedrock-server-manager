"""Comprehensive tests for multi-target scheduler Stages 1-6."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from bedrock_server_manager import (
    PluginBase,
    ServerPlayerTargetModel,
    ServerTargetModel,
    TargetModel,
    TargetOption,
    resource_ids_field,
    scheduled_task,
    target_adapter,
)
from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.models.scheduler import (
    ControlScheduleRequest,
    SaveScheduleRequest,
)
from bedrock_server_manager.plugins.sdk.version import PLUGIN_API_VERSION
from bedrock_server_manager.scheduler.planner import ExecutionPlanner
from bedrock_server_manager.scheduler.tasks import TaskDefinition
from bedrock_server_manager.state.settings import ExecutionPolicy, ScheduledTask


async def _drain(service, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while service.coordinator.active_count > 0:
            await asyncio.sleep(0.01)


async def _register_servers(app_context, *names: str) -> None:
    for name in names:
        await app_context.server_service.register_or_update_server(name)
    await app_context.reload()


def test_target_models_enforce_explicit_lists_without_all_selector():
    model = ServerTargetModel(servers=["alpha", "beta", "alpha"])
    assert model.servers == ["alpha", "beta"]

    with pytest.raises(ValueError):
        ServerTargetModel(servers="all")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        ServerTargetModel(servers=[])

    with pytest.raises(ValueError):
        ServerTargetModel(servers=["   "])

    schema = ServerPlayerTargetModel.model_json_schema()
    assert schema["properties"]["servers"]["x-bsm-resource"] == "servers"
    assert schema["properties"]["players"]["x-bsm-resource"] == "players"


def test_execution_planner_fan_out_composite_batch_stagger_and_cap():
    planner = ExecutionPlanner(max_fan_out=4)

    async def noop(**kwargs):
        return None

    composite_def = TaskDefinition(
        name="demo:composite",
        handler=noop,
        target_model=ServerPlayerTargetModel,
        fan_out=True,
    )
    now = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
    plan = planner.plan(
        "s1",
        {
            "targets": {"servers": ["s1", "s2"], "players": ["p1", "p2"]},
            "execution": {"mode": "staggered", "delay_seconds": 30},
        },
        composite_def,
        slot="slot-1",
        now=now,
    )
    assert len(plan.targets) == 4
    assert [t.target_key for t in plan.targets] == [
        "players:p1|servers:s1",
        "players:p2|servers:s1",
        "players:p1|servers:s2",
        "players:p2|servers:s2",
    ]
    assert plan.targets[0].not_before is None
    assert plan.targets[1].not_before == (now + timedelta(seconds=30)).isoformat()
    assert plan.targets[2].not_before == (now + timedelta(seconds=60)).isoformat()
    assert plan.targets[3].not_before == (now + timedelta(seconds=90)).isoformat()

    # Exceeding max_fan_out raises UserInputError
    with pytest.raises(UserInputError, match="exceeding|more than"):
        planner.plan(
            "s1",
            {
                "targets": {"servers": ["s1", "s2", "s3"], "players": ["p1", "p2"]},
                "execution": {"mode": "parallel"},
            },
            composite_def,
            slot="slot-2",
            now=now,
        )

    # Batch mode produces 1 unit with full payload
    batch_def = TaskDefinition(
        name="demo:batch",
        handler=noop,
        target_model=ServerTargetModel,
        fan_out=False,
        execution_modes=("parallel",),
    )
    batch_plan = planner.plan(
        "b1",
        {
            "targets": {"servers": ["s1", "s2"]},
            "execution": {"mode": "parallel"},
        },
        batch_def,
        slot="slot-3",
        now=now,
    )
    assert len(batch_plan.targets) == 1
    assert batch_plan.targets[0].target_key == "batch"
    assert batch_plan.targets[0].target_payload == {"servers": ["s1", "s2"]}

    # Targetless task rejects non-empty targets
    global_def = TaskDefinition(
        name="demo:global",
        handler=noop,
        target_model=None,
        execution_modes=("parallel",),
    )
    with pytest.raises(UserInputError, match="does not accept targets"):
        planner.validate_targets(global_def, {"servers": ["s1"]})


async def test_coordinator_parallel_sequential_fail_stop_and_in_place_retry(
    app_context,
):
    await _register_servers(app_context, "srv_a", "srv_b", "srv_c")
    service = app_context.scheduler

    order: list[str] = []
    fail_targets = {"srv_b"}

    async def multi_handler(*, target: str, options: dict, execution_context: dict):
        order.append(target)
        if target in fail_targets:
            raise RuntimeError(f"boom on {target}")

    service.tasks.register(
        "test:multi",
        multi_handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )

    # Sequential with fail-stop (continue_on_failure=False)
    await service.save(
        SaveScheduleRequest(
            schedule_id="seq-stop",
            configuration=ScheduledTask(
                task="test:multi",
                targets={"servers": ["srv_a", "srv_b", "srv_c"]},
                execution=ExecutionPolicy(
                    mode="sequential",
                    delay_seconds=0,
                    continue_on_failure=False,
                ),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="seq-stop", action="run_now")
    )

    # Tick through sequential targets
    for _ in range(5):
        await service.tick_once()
        await _drain(service)

    groups = await service.repository.list_execution_groups("seq-stop")
    assert len(groups) == 1
    detail = await service.get_group(groups[0]["group_id"])
    assert detail.status == "partial"
    assert detail.completed_targets == 1
    assert detail.failed_targets == 1
    assert detail.skipped_targets == 1
    by_key = {t.target_key: t for t in detail.targets}
    assert by_key["servers:srv_a"].status == "completed"
    assert by_key["servers:srv_b"].status == "failed"
    assert by_key["servers:srv_c"].status == "skipped"
    assert order == ["srv_a", "srv_b"]

    # Fix srv_b and trigger in-place Retry Failed:
    # srv_a MUST NOT re-run; srv_b and skipped srv_c both run and complete!
    fail_targets.clear()
    retried = await service.retry_group(detail.group_id)
    assert retried.group_id == detail.group_id
    by_key_retry = {t.target_key: t for t in retried.targets}
    assert by_key_retry["servers:srv_a"].status == "completed"
    assert by_key_retry["servers:srv_b"].status == "pending"
    assert by_key_retry["servers:srv_b"].retry_count == 1
    assert by_key_retry["servers:srv_c"].status == "pending"
    assert by_key_retry["servers:srv_c"].retry_count == 1

    for _ in range(5):
        await service.tick_once()
        await _drain(service)

    final_detail = await service.get_group(detail.group_id)
    assert final_detail.status == "completed"
    assert final_detail.completed_targets == 3
    assert final_detail.failed_targets == 0
    assert final_detail.skipped_targets == 0
    assert order == ["srv_a", "srv_b", "srv_b", "srv_c"]


async def test_fail_stop_in_parallel_lets_inflight_finish_and_skips_pending(
    app_context,
):
    await _register_servers(app_context, "p1", "p2", "p3")
    service = app_context.scheduler
    p1_started = asyncio.Event()
    p1_release = asyncio.Event()
    completed: list[str] = []

    async def parallel_handler(*, target: str, options: dict):
        if target == "p1":
            p1_started.set()
            await p1_release.wait()
            completed.append("p1")
        elif target == "p2":
            await p1_started.wait()
            raise RuntimeError("p2 failed")
        else:
            completed.append("p3")

    service.tasks.register(
        "test:parallel_stop",
        parallel_handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="par-stop",
            configuration=ScheduledTask(
                task="test:parallel_stop",
                targets={"servers": ["p1", "p2", "p3"]},
                execution=ExecutionPolicy(
                    mode="parallel",
                    max_concurrency=2,
                    continue_on_failure=False,
                ),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="par-stop", action="run_now")
    )
    # First dispatch starts p1 and p2 (max_concurrency=2); p3 stays pending
    await service.tick_once()
    await p1_started.wait()
    # Wait briefly for p2 to fail and mark p3 skipped while p1 is still in-flight
    await asyncio.sleep(0.05)
    p1_release.set()
    await _drain(service)

    groups = await service.repository.list_execution_groups("par-stop")
    detail = await service.get_group(groups[0]["group_id"])
    by_key = {t.target_key: t.status for t in detail.targets}
    assert by_key == {
        "servers:p1": "completed",
        "servers:p2": "failed",
        "servers:p3": "skipped",
    }
    assert completed == ["p1"]


async def test_overlap_policies_skip_queue_and_allow(app_context):
    await _register_servers(app_context, "ov1")
    service = app_context.scheduler
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_handler(*, target: str, options: dict):
        started.set()
        await release.wait()

    service.tasks.register(
        "test:slow",
        slow_handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )

    # 1. overlap_policy="skip" rejects overlapping run_now
    await service.save(
        SaveScheduleRequest(
            schedule_id="ov-skip",
            configuration=ScheduledTask(
                task="test:slow",
                targets={"servers": ["ov1"]},
                execution=ExecutionPolicy(overlap_policy="skip"),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="ov-skip", action="run_now")
    )
    await service.tick_once()
    await started.wait()
    with pytest.raises(UserInputError, match="already running"):
        await service.control(
            ControlScheduleRequest(schedule_id="ov-skip", action="run_now")
        )
    release.set()
    await _drain(service)

    # 2. overlap_policy="queue" allows 1 queued pending group, rejects a 2nd
    started.clear()
    release.clear()
    await service.save(
        SaveScheduleRequest(
            schedule_id="ov-queue",
            configuration=ScheduledTask(
                task="test:slow",
                targets={"servers": ["ov1"]},
                execution=ExecutionPolicy(overlap_policy="queue"),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="ov-queue", action="run_now")
    )
    await service.tick_once()
    await started.wait()
    await service.control(
        ControlScheduleRequest(schedule_id="ov-queue", action="run_now")
    )
    with pytest.raises(UserInputError, match="queued run"):
        await service.control(
            ControlScheduleRequest(schedule_id="ov-queue", action="run_now")
        )
    release.set()
    await _drain(service)
    # Dispatch queued second group
    await service.tick_once()
    await _drain(service)
    groups = await service.repository.list_execution_groups("ov-queue")
    assert len(groups) == 2
    assert all(g["status"] == "completed" for g in groups)


async def test_startup_crash_recovery_resumes_pending_and_reconciles_running(
    app_context,
):
    await _register_servers(app_context, "rec_a", "rec_b", "rec_c")
    service = app_context.scheduler
    ran: list[str] = []

    async def rec_handler(*, target: str, options: dict):
        ran.append(target)

    async def reconcile_fn(server, idempotency_key: str) -> bool:
        return getattr(server, "server_name", None) == "rec_b"

    service.tasks.register(
        "test:recover",
        rec_handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
        reconcile_handler=reconcile_fn,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="crash-job",
            configuration=ScheduledTask(
                task="test:recover",
                targets={"servers": ["rec_a", "rec_b", "rec_c"]},
            ),
        )
    )
    # Simulate crash mid-group: rec_a completed, rec_b running (reconcilable), rec_c pending
    await service.repository.create_execution_group(
        "crash-job",
        group_id="c" * 32,
        slot="slot-crash",
        trigger_type="scheduled",
        execution_mode="parallel",
        delay_seconds=0,
        max_concurrency=None,
        continue_on_failure=True,
        targets=[
            {
                "execution_id": "e1" + "0" * 30,
                "target_key": "servers:rec_a",
                "target_payload": {"servers": "rec_a"},
                "sequence_index": 0,
                "status": "completed",
                "attempts": 1,
                "idempotency_key": "slot-crash:servers:rec_a",
            },
            {
                "execution_id": "e2" + "0" * 30,
                "target_key": "servers:rec_b",
                "target_payload": {"servers": "rec_b"},
                "sequence_index": 1,
                "status": "running",
                "attempts": 1,
                "lease": "dead-lease",
                "idempotency_key": "slot-crash:servers:rec_b",
            },
            {
                "execution_id": "e3" + "0" * 30,
                "target_key": "servers:rec_c",
                "target_payload": {"servers": "rec_c"},
                "sequence_index": 2,
                "status": "pending",
                "attempts": 0,
                "idempotency_key": "slot-crash:servers:rec_c",
            },
        ],
        status="running",
    )

    interrupted = await service.repository.recover()
    await service._reconcile_recovered_targets(interrupted)
    await service.tick_once()
    await _drain(service)

    detail = await service.get_group("c" * 32)
    assert detail.status == "completed"
    assert detail.completed_targets == 3
    # rec_a was already completed, rec_b was reconciled, ONLY rec_c executed!
    assert ran == ["rec_c"]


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


def test_alembic_migration_4_2_migrates_legacy_schedules_and_runs(tmp_path):
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config("src/bedrock_server_manager/db/alembic.ini")
    cfg.set_main_option("script_location", "src/bedrock_server_manager/db/migrations")
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to the 4.1 revision immediately preceding the consolidated 4.2 migration
    command.upgrade(cfg, "g83c712e49a0")

    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-backup",
                "cfg": '{"task":"backup:create","server_name":"survival","enabled":true,"time":"03:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":15,"options":{}}',
                "st": '{"status":"completed","attempts":1}',
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-global",
                "cfg": '{"task":"system:sync_marketplace_sources","server_name":"survival","enabled":true,"time":"04:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":5,"options":{}}',
                "st": '{"status":"waiting","attempts":0}',
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO schedule_runs (run_id, schedule_id, slot, status, started_at, finished_at, correlation_id, error) "
                "VALUES (:rid, :sid, :slot, :status, :started, :finished, :corr, :err)"
            ),
            {
                "rid": "r" * 32,
                "sid": "legacy-backup",
                "slot": "schedule:legacy-backup:abc:2026-12-27T03:00:00+00:00",
                "status": "completed",
                "started": "2026-12-27T03:00:00+00:00",
                "finished": "2026-12-27T03:01:00+00:00",
                "corr": "corr-1",
                "err": None,
            },
        )

    # Upgrade to head (consolidated 4.2 migration h94d823f5ab1)
    command.upgrade(cfg, "head")

    inspector = sa.inspect(engine)
    assert inspector.has_table("execution_groups")
    assert inspector.has_table("target_executions")
    assert not inspector.has_table("schedule_runs")

    import json

    with engine.connect() as conn:
        rows = {
            r[0]: json.loads(r[1]) if isinstance(r[1], str) else r[1]
            for r in conn.execute(
                sa.text("SELECT schedule_id, configuration FROM schedules")
            ).fetchall()
        }
        assert "server_name" not in rows["legacy-backup"]
        assert "stagger_minutes" not in rows["legacy-backup"]
        assert rows["legacy-backup"]["targets"] == {"servers": ["survival"]}
        assert rows["legacy-backup"]["execution"]["mode"] == "parallel"
        assert rows["legacy-global"]["targets"] is None

        groups = conn.execute(
            sa.text(
                "SELECT group_id, schedule_id, status, total_targets, completed_targets FROM execution_groups"
            )
        ).fetchall()
        assert len(groups) == 1
        assert groups[0] == ("r" * 32, "legacy-backup", "completed", 1, 1)

        targets = conn.execute(
            sa.text("SELECT execution_id, target_key, status FROM target_executions")
        ).fetchall()
        assert len(targets) == 1
        assert targets[0] == ("r" * 32, "servers:survival", "completed")

    # Downgrade back to g83c712e49a0 restores schedule_runs cleanly
    command.downgrade(cfg, "g83c712e49a0")
    inspector = sa.inspect(engine)
    assert inspector.has_table("schedule_runs")
    assert not inspector.has_table("execution_groups")
    assert not inspector.has_table("target_executions")
    engine.dispose()
