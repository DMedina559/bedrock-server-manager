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
from bedrock_server_manager.scheduler.planner import (
    ExecutionPlanner,
    build_idempotency_key,
    build_target_key,
)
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
        task_name="test:recover",
    )

    interrupted = await service.repository.recover()
    # Simulate an edited live configuration; reconciliation must still use
    # the task identity persisted with the group.
    config, _ = (await service.configurations())["crash-job"]
    await service.repository.save("crash-job", {**config, "task": "test:other"})
    await service._reconcile_recovered_targets(interrupted)
    await service.repository.save("crash-job", config)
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
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-plugin",
                "cfg": '{"task":"demo_plugin:nightly_maintenance","server_name":"survival","enabled":true,"time":"05:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":10,"options":{"notify":true}}',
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
        assert "server_name" not in rows["legacy-plugin"]
        assert rows["legacy-plugin"]["targets"] == {"servers": ["survival"]}
        assert rows["legacy-plugin"]["options"] == {"notify": True}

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


def test_target_key_and_idempotency_key_prevent_type_and_delimiter_collisions():
    k_int = build_target_key({"a": 1})
    k_str = build_target_key({"a": "1"})
    assert k_int != k_str

    k_delim_1 = build_target_key({"a": "x|b:y"})
    k_delim_2 = build_target_key({"a": "x", "b": "y"})
    assert k_delim_1 != k_delim_2

    idem_int = build_idempotency_key("slot-1", k_int, target_payload={"a": 1})
    idem_str = build_idempotency_key("slot-1", k_str, target_payload={"a": "1"})
    assert idem_int != idem_str
    assert len(idem_int) <= 255


@pytest.mark.asyncio
async def test_shutdown_while_waiting_for_global_capacity_does_not_leak_lease(
    app_context,
):
    await _register_servers(app_context, "cap-1", "cap-2")
    service = app_context.scheduler
    service.coordinator.set_concurrency_limit(1)

    first_started = asyncio.Event()
    release_first = asyncio.Event()

    async def slow_task(server_name: str, options: dict):
        if server_name == "cap-1":
            first_started.set()
            await release_first.wait()

    service.tasks.register(
        "test:cap_cancel",
        slow_task,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="cap-sched",
            configuration=ScheduledTask(
                task="test:cap_cancel",
                targets={"servers": ["cap-1", "cap-2"]},
                execution=ExecutionPolicy(mode="parallel", max_concurrency=2),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="cap-sched", action="run_now")
    )
    await service.tick_once()
    await asyncio.wait_for(first_started.wait(), timeout=2.0)

    # Active workers reject concurrency limit changes
    with pytest.raises(RuntimeError, match="active"):
        service.coordinator.set_concurrency_limit(2)

    # Shutdown cancels both the running worker (cap-1) and the semaphore-queued worker (cap-2)
    await service.coordinator.shutdown()

    groups = await service.list_groups("cap-sched")
    detail = await service.get_group(groups.groups[0].group_id)
    by_key = {t.target_key: t.status for t in detail.targets}
    assert by_key["servers:cap-1"] == "interrupted"
    # cap-2 never acquired the global semaphore so it was never claimed as running
    assert by_key["servers:cap-2"] == "pending"


@pytest.mark.asyncio
async def test_sequential_execution_waits_for_retrying_target_before_advancing(
    app_context,
):
    await _register_servers(app_context, "seq-r1", "seq-r2")
    service = app_context.scheduler
    ran: list[str] = []

    async def flaky_seq(server_name: str, options: dict):
        ran.append(server_name)
        if server_name == "seq-r1":
            raise RuntimeError("transient boom")

    service.tasks.register(
        "test:seq_retry",
        flaky_seq,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="seq-retry-sched",
            configuration=ScheduledTask(
                task="test:seq_retry",
                targets={"servers": ["seq-r1", "seq-r2"]},
                execution=ExecutionPolicy(mode="sequential", continue_on_failure=False),
            ),
        )
    )

    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    definition = service.tasks.get_task_definition("test:seq_retry")
    assert definition is not None
    rows = await service.configurations()
    cfg = rows["seq-retry-sched"][0]
    plan = service.planner.plan(
        "seq-retry-sched",
        cfg,
        definition,
        slot="schedule:seq-retry-sched:test:2026-12-28T12:00:00+00:00",
        trigger_type="scheduled",
        now=now,
    )
    await service.repository.create_execution_group(
        "seq-retry-sched",
        group_id=plan.group_id,
        slot=plan.slot,
        trigger_type=plan.trigger_type,
        execution_mode=plan.execution_mode,
        delay_seconds=plan.delay_seconds,
        max_concurrency=plan.max_concurrency,
        continue_on_failure=plan.continue_on_failure,
        targets=[t.to_repo_dict() for t in plan.targets],
        task_name=plan.task_name,
        options_snapshot=plan.options_snapshot,
        config_revision=plan.config_revision,
    )

    # First tick runs seq-r1, which fails and schedules next_retry_at in the future
    await service.tick_once(now=now)
    await _drain(service)
    assert ran == ["seq-r1"]

    # Second tick before next_retry_at must NOT advance to seq-r2
    await service.tick_once(now=now + timedelta(seconds=5))
    await _drain(service)
    assert ran == ["seq-r1"]

    # next_wakeup_delay should wait for seq-r1's next_retry_at rather than returning 0
    active = await service.repository.list_active_groups()
    delay = service.coordinator.next_wakeup_delay(
        active,
        now + timedelta(seconds=5),
        schedule_configs={"seq-retry-sched": cfg},
    )
    assert delay is not None and delay > 10.0


@pytest.mark.asyncio
async def test_immutable_group_snapshots_and_active_group_target_edit_guard(
    app_context,
):
    await _register_servers(app_context, "snap-1", "snap-2")
    service = app_context.scheduler
    observed_options: list[dict] = []
    fail_once = {"flag": True}

    from pydantic import BaseModel

    class SnapOptions(BaseModel):
        tag: str = "v1"

    async def snap_task(server_name: str, options: dict):
        observed_options.append({"server": server_name, "tag": options.get("tag")})
        if server_name == "snap-2" and fail_once["flag"]:
            fail_once["flag"] = False
            raise RuntimeError("fail once on snap-2")

    service.tasks.register(
        "test:snap_task",
        snap_task,
        options_model=SnapOptions,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )

    await service.save(
        SaveScheduleRequest(
            schedule_id="snap-sched",
            configuration=ScheduledTask(
                task="test:snap_task",
                targets={"servers": ["snap-1", "snap-2"]},
                options={"tag": "v1"},
                execution=ExecutionPolicy(mode="sequential"),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="snap-sched", action="run_now")
    )

    # Persisted active group blocks target edits even before any worker is launched
    with pytest.raises(UserInputError, match="active schedule run"):
        await service.save(
            SaveScheduleRequest(
                schedule_id="snap-sched",
                configuration=ScheduledTask(
                    task="test:snap_task",
                    targets={"servers": ["snap-1"]},
                    options={"tag": "v2"},
                    execution=ExecutionPolicy(mode="sequential"),
                ),
            )
        )

    # Edit options to v2 while group is pending/active (targets unchanged)
    await service.save(
        SaveScheduleRequest(
            schedule_id="snap-sched",
            configuration=ScheduledTask(
                task="test:snap_task",
                targets={"servers": ["snap-1", "snap-2"]},
                options={"tag": "v2"},
                execution=ExecutionPolicy(mode="sequential"),
            ),
        )
    )

    # Run snap-1 then snap-2 (which fails once), then retry group — all must see original "v1"!
    await service.tick_once()
    await _drain(service)
    await service.tick_once()
    await _drain(service)

    groups = await service.list_groups("snap-sched")
    gid = groups.groups[0].group_id
    detail = await service.get_group(gid)
    assert detail.status == "partial"
    assert detail.options_snapshot == {"tag": "v1"}

    await service.retry_group(gid)
    await service.tick_once()
    await _drain(service)

    assert all(entry["tag"] == "v1" for entry in observed_options)


@pytest.mark.asyncio
async def test_batch_mode_uses_persisted_target_payload_on_retry(app_context):
    await _register_servers(app_context, "b-1", "b-2")
    service = app_context.scheduler
    seen_batches: list[dict] = []
    fail_once = {"flag": True}

    async def batch_task(targets: dict, options: dict):
        seen_batches.append(dict(targets))
        if fail_once["flag"]:
            fail_once["flag"] = False
            raise RuntimeError("first batch attempt failed")

    service.tasks.register(
        "test:batch_snap",
        batch_task,
        target_model=ServerTargetModel,
        fan_out=False,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="batch-sched",
            configuration=ScheduledTask(
                task="test:batch_snap",
                targets={"servers": ["b-1", "b-2"]},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="batch-sched", action="run_now")
    )
    await service.tick_once()
    await _drain(service)

    groups = await service.list_groups("batch-sched")
    gid = groups.groups[0].group_id

    # Modify schedule targets to only b-1 after the failed batch group finished
    await service.save(
        SaveScheduleRequest(
            schedule_id="batch-sched",
            configuration=ScheduledTask(
                task="test:batch_snap",
                targets={"servers": ["b-1"]},
            ),
        )
    )

    # Retrying the historical group must still deliver its original persisted targets ["b-1", "b-2"]
    await service.retry_group(gid)
    await service.tick_once()
    await _drain(service)

    assert seen_batches == [
        {"servers": ["b-1", "b-2"]},
        {"servers": ["b-1", "b-2"]},
    ]


@pytest.mark.asyncio
async def test_transient_target_resolver_error_is_retriable(app_context):
    service = app_context.scheduler
    attempts = {"count": 0}

    class FlakyTargets(TargetModel):
        items: list[str] = resource_ids_field("test:flaky", description="Items")

    async def enum_items(_ctx):
        return [TargetOption(id="item-1", label="Item 1")]

    async def resolve_item(_ctx, item_id: str):
        attempts["count"] += 1
        if attempts["count"] == 2:
            # 1st call is save() validation; 2nd call is execution -> transient outage
            raise RuntimeError("temporary upstream outage")
        return item_id

    async def run_item(target: dict, options: dict):
        return None

    service.targets.register("test:flaky", enum_items, resolve_fn=resolve_item)
    service.tasks.register(
        "test:flaky_task",
        run_item,
        target_model=FlakyTargets,
        requires_server_lock=False,
    )

    await service.save(
        SaveScheduleRequest(
            schedule_id="flaky-sched",
            configuration=ScheduledTask(
                task="test:flaky_task",
                targets={"items": ["item-1"]},
            ),
        )
    )
    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    definition = service.tasks.get_task_definition("test:flaky_task")
    assert definition is not None
    rows = await service.configurations()
    cfg = rows["flaky-sched"][0]
    plan = service.planner.plan(
        "flaky-sched",
        cfg,
        definition,
        slot="schedule:flaky-sched:test:2026-12-28T12:00:00+00:00",
        trigger_type="scheduled",
        now=now,
    )
    await service.repository.create_execution_group(
        "flaky-sched",
        group_id=plan.group_id,
        slot=plan.slot,
        trigger_type=plan.trigger_type,
        execution_mode=plan.execution_mode,
        delay_seconds=plan.delay_seconds,
        max_concurrency=plan.max_concurrency,
        continue_on_failure=plan.continue_on_failure,
        targets=[t.to_repo_dict() for t in plan.targets],
        task_name=plan.task_name,
        options_snapshot=plan.options_snapshot,
        config_revision=plan.config_revision,
    )
    await service.tick_once(now=now)
    await _drain(service)

    detail = await service.get_group(plan.group_id)
    assert detail.targets[0].status == "failed"
    # Transient RuntimeError must schedule an automatic retry instead of permanent TargetNotFoundError
    assert detail.targets[0].next_retry_at is not None


@pytest.mark.asyncio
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


@pytest.mark.asyncio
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


def test_alembic_migration_preserves_completed_slot_identity(tmp_path):
    import json

    from bedrock_server_manager.scheduler.engine import signature

    db_file = tmp_path / "slot_migration.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config("src/bedrock_server_manager/db/alembic.ini")
    cfg.set_main_option("script_location", "src/bedrock_server_manager/db/migrations")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "g83c712e49a0")
    old_cfg = {
        "task": "backup:create",
        "server_name": "survival",
        "enabled": True,
        "time": "03:00",
        "timezone": "UTC",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "catch_up": True,
        "stagger_minutes": 0,
        "options": {},
    }
    old_sig = signature(old_cfg)
    old_slot = f"schedule:daily-slot:{old_sig}:2026-12-28T03:00:00+00:00"
    old_state = {
        "status": "completed",
        "slot": old_slot,
        "last_planned_slot": old_slot,
        "completed_slots": [old_slot],
    }

    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "daily-slot",
                "cfg": json.dumps(old_cfg),
                "st": json.dumps(old_state),
            },
        )

    command.upgrade(cfg, "head")

    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT configuration, state FROM schedules WHERE schedule_id = 'daily-slot'"
            )
        ).fetchone()
        assert row is not None
        new_cfg = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        new_state = json.loads(row[1]) if isinstance(row[1], str) else row[1]

    new_sig = signature(new_cfg)
    expected_slot = f"schedule:daily-slot:{new_sig}:2026-12-28T03:00:00+00:00"
    assert new_state["slot"] == expected_slot
    assert new_state["last_planned_slot"] == expected_slot
    assert expected_slot in new_state["completed_slots"]
    engine.dispose()


@pytest.mark.asyncio
async def test_cancellation_during_claim_transaction_releases_lease(app_context):
    await _register_servers(app_context, "claim-s1")
    service = app_context.scheduler

    async def noop(server_name: str, options: dict):
        return None

    service.tasks.register(
        "test:claim_cancel",
        noop,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="claim-cancel-sched",
            configuration=ScheduledTask(
                task="test:claim_cancel",
                targets={"servers": ["claim-s1"]},
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="claim-cancel-sched", action="run_now")
    )

    entered_claim = asyncio.Event()
    allow_claim_finish = asyncio.Event()
    orig_claim = service.repository.claim_target_execution

    async def slow_claim(*args, **kwargs):
        entered_claim.set()
        await allow_claim_finish.wait()
        return await orig_claim(*args, **kwargs)

    service.repository.claim_target_execution = slow_claim  # type: ignore[method-assign]
    try:
        await service.tick_once()
        await asyncio.wait_for(entered_claim.wait(), timeout=2.0)

        # Cancel the worker while claim_target_execution is mid-flight, then let the commit finish
        shutdown_task = asyncio.create_task(service.coordinator.shutdown())
        await asyncio.sleep(0.02)
        allow_claim_finish.set()
        await shutdown_task
    finally:
        service.repository.claim_target_execution = orig_claim  # type: ignore[method-assign]

    groups = await service.list_groups("claim-cancel-sched")
    detail = await service.get_group(groups.groups[0].group_id)
    assert detail.targets[0].status == "interrupted"


@pytest.mark.asyncio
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


async def test_composite_availability_requires_a_complete_execution_unit(app_context):
    await _register_servers(app_context, "avail-a", "avail-b", "avail-c")
    service = app_context.scheduler

    async def noop(*, target, options):
        pass

    service.tasks.register(
        "test:composite_availability",
        noop,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
    )
    service.targets.register(
        "players",
        lambda: [
            TargetOption(id="p1", label="p1"),
            TargetOption(id="p2", label="p2"),
        ],
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="availability",
            configuration=ScheduledTask(
                task="test:composite_availability",
                targets={
                    "servers": ["avail-a", "avail-b", "avail-c"],
                    "players": ["p1", "p2"],
                },
            ),
        )
    )
    service.targets.register("players", lambda: [])
    result = await service.snapshot()
    entry = next(
        item for item in result.schedules if item.schedule_id == "availability"
    )
    assert not entry.available
    assert set(entry.missing_targets) == {"players:p1", "players:p2"}


async def test_sequential_failure_respects_delay_when_continuing(app_context):
    await _register_servers(app_context, "delay-a", "delay-b")
    service = app_context.scheduler

    async def handler(*, target: str, options: dict):
        if target == "delay-a":
            raise RuntimeError("terminal failure")

    service.tasks.register(
        "test:delay_failure",
        handler,
        target_model=ServerTargetModel,
        requires_server_lock=False,
    )
    await service.save(
        SaveScheduleRequest(
            schedule_id="delay-failure",
            configuration=ScheduledTask(
                task="test:delay_failure",
                targets={"servers": ["delay-a", "delay-b"]},
                execution=ExecutionPolicy(
                    mode="sequential", delay_seconds=60, continue_on_failure=True
                ),
            ),
        )
    )
    await service.control(
        ControlScheduleRequest(schedule_id="delay-failure", action="run_now")
    )
    await service.tick_once()
    await _drain(service)
    group = (await service.list_groups("delay-failure")).groups[0]
    detail = await service.get_group(group.group_id)
    first, second = detail.targets
    assert first.status == "failed"
    assert second.status == "pending"
    assert second.not_before is not None
    assert datetime.fromisoformat(second.not_before) >= (
        datetime.fromisoformat(first.finished_at) + timedelta(seconds=60)
    )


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
