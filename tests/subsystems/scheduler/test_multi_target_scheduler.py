"""Standalone multi-target scheduler coordinator tests (zero BSM fixtures)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

from bedrock_server_manager import (
    ServerPlayerTargetModel,
    ServerTargetModel,
    TargetModel,
    TargetOption,
    resource_ids_field,
)
from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.models.scheduler import (
    ControlScheduleRequest,
    SaveScheduleRequest,
)
from bedrock_server_manager.scheduler.service import Scheduler
from bedrock_server_manager.state.app_state import AppState
from bedrock_server_manager.state.settings import ExecutionPolicy, ScheduledTask


async def _drain(service, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while service.coordinator.active_count > 0:
            await asyncio.sleep(0.01)


@pytest_asyncio.fixture
async def app_context(db, storage):
    """Standalone multi-target Scheduler harness with zero BSM AppContext."""
    state = AppState()
    await storage.load_state(state)
    servers: set[str] = set()
    scheduler = Scheduler(
        context=None,
        repository=storage.scheduler_repo,
        register_builtins=False,
        target_resolver=lambda name: SimpleNamespace(server_name=name),
        target_enumerator=lambda: sorted(servers),
        readiness_check=lambda: True,
    )
    try:
        yield SimpleNamespace(
            scheduler=scheduler,
            storage=storage,
            db=db,
            state=state,
            registered_servers=servers,
        )
    finally:
        await scheduler.shutdown()


async def _register_servers(app_context, *names: str) -> None:
    app_context.registered_servers.update(names)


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
