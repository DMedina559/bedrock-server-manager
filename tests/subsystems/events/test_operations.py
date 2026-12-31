"""Standalone tests for OperationService chains, scopes, concurrency, and history."""

import asyncio

import pytest
from pydantic import ValidationError

from bedrock_server_manager.events import (
    EventActivityQuery,
    EventBus,
    EventOptions,
)
from bedrock_server_manager.events.operations import (
    OperationActivityQuery,
    OperationService,
)


async def test_global_operations_include_independent_active_chains_and_bounded_results():
    service = OperationService(history_limit=2)
    ready = asyncio.Queue()
    release = asyncio.Event()

    async def work(server):
        with service.scope("root", server_name=server) as root:
            with service.scope("step", server_name=server) as step:
                ready.put_nowait((root.snapshot, step.snapshot))
                await release.wait()
            assert len(service.results()) == 1

    tasks = [asyncio.create_task(work(name)) for name in ("alpha", "beta")]
    try:
        first, second = await ready.get(), await ready.get()
        assert first[0].sequence_id != second[0].sequence_id
        assert service.current() is None and service.results() == ()
        activity = service.activity()
        assert activity.active_operations == 4 and activity.active_sequences == 2
        assert len(activity.active) == 4
        child = next(
            item
            for item in activity.active
            if item.operation_id == first[1].operation_id
        )
        assert child.parent_operation_id == first[0].operation_id
        assert child.root_operation_id == first[0].operation_id
        selected = service.activity(
            OperationActivityQuery(server_name="alpha", limit=1)
        )
        assert len(selected.active) == 1 and selected.active_truncated
        assert service.activity(
            OperationActivityQuery(operation_id=child.operation_id)
        ).active == [child]
    finally:
        release.set()
        await asyncio.gather(*tasks)
    activity = service.activity()
    assert not activity.active and not activity.active_sequences
    assert (
        len(activity.recent) == 2
        and activity.completed == 4
        and activity.recent_truncated
    )
    assert service.results() == ()
    activity.recent.clear()
    assert len(service.activity().recent) == 2


@pytest.mark.parametrize(
    "error,status", [(ValueError, "failed"), (asyncio.CancelledError, "cancelled")]
)
async def test_global_operation_failures_cleanup_and_keep_final_outcomes(error, status):
    service = OperationService()
    with pytest.raises(error):
        with service.scope("failed"):
            raise error()
    activity = service.activity()
    assert not activity.active and not activity.active_sequences
    assert activity.recent[0].status == status
    assert activity.recent[0].outcome == status
    assert service.current() is None


async def test_event_activity_filters_across_chains_and_survives_disabled_event_history():
    bus = EventBus()
    operations = []
    for server in ("alpha", "beta"):
        with bus.operations.scope("workflow", server_name=server) as operation:
            operations.append(operation.snapshot)
            await bus.emit(
                "sample", {"secret": "PAYLOAD-SECRET"}, source="plugin:probe"
            )
    records = bus.diagnostics().recent
    assert len({item.sequence_id for item in records}) == 2
    selected = bus.diagnostics(
        EventActivityQuery(
            server_name="alpha", operation_name="workflow", source="plugin:probe"
        )
    )
    assert len(selected.recent) == 1
    assert selected.recent[0].operation_id == operations[0].operation_id
    assert selected.recent[0].sequence_id == operations[0].sequence_id
    assert "PAYLOAD-SECRET" not in selected.model_dump_json()
    assert not bus.diagnostics(EventActivityQuery(sequence_id="missing")).recent
    await bus.close()
    without_history = EventBus(EventOptions(history_limit=0))
    with without_history.operations.scope("work"):
        await without_history.emit("sample")
    assert not without_history.diagnostics().recent
    assert without_history.operations.activity().recent[0].name == "work"
    await without_history.close()


async def test_scope_bounds_immutability_failure_and_child_task_isolation():
    service = OperationService(history_limit=1)
    with service.scope("root") as root:
        with service.scope("first"):
            pass
        with pytest.raises(ValueError):
            with service.scope("second"):
                raise ValueError("failure")
        assert service.sequence().results_truncated
        assert service.results()[0].status == "failed"
        with pytest.raises(ValidationError):
            service.current().name = "changed"

        async def independent():
            assert service.current() is None
            with service.scope("child_task") as child:
                assert child.snapshot.sequence_id != root.snapshot.sequence_id

        await asyncio.create_task(independent())
        assert service.current().operation_id == root.snapshot.operation_id
    assert service.current() is None
    assert service.results() == ()
    with service.scope("new"):
        assert service.results() == ()


async def test_operation_results_survive_disabled_event_history():
    from bedrock_server_manager.events import EventBus
    from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api

    bus = EventBus(EventOptions(history_limit=0))
    api = create_app_api("application", None, is_core=True, events=bus)
    with bus.operations.scope("root"):
        with bus.operations.scope("backup.create") as backup:
            backup.finish("completed", scope=("world",))
        await bus.emit("example")
        assert bus.diagnostics().recent == []
        assert api.operations.results()[0].outcome == "completed"
    await bus.close()


async def test_active_results_capacity_concurrency_and_cancellation():
    from bedrock_server_manager.error import OperationConflictError

    service = OperationService(max_sequences=1)
    with service.scope("root") as root:
        with service.scope("backup.create") as active:
            active.finish("completed", scope=("world",))
            assert service.results() == ()

        async def capacity():
            with pytest.raises(OperationConflictError):
                with service.scope("independent"):
                    pass

        await asyncio.create_task(capacity())
        assert service.results()[0].parent_operation_id == root.snapshot.operation_id

    entered = asyncio.Event()
    handles = []

    async def cancelled():
        with service.scope("cancelled") as operation:
            handles.append(operation)
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(cancelled())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert handles[0].snapshot.status == "cancelled"
    with service.scope("after_cancellation"):
        assert service.results() == ()

    isolated = OperationService()
    barrier = asyncio.Event()
    ids = []

    async def concurrent(name):
        with isolated.scope(name) as operation:
            ids.append(operation.snapshot.sequence_id)
            if len(ids) == 2:
                barrier.set()
            await barrier.wait()
            with isolated.scope("nested") as nested:
                nested.finish(name)
            assert [item.outcome for item in isolated.results()] == [name]

    await asyncio.gather(concurrent("one"), concurrent("two"))
    assert len(set(ids)) == 2


async def test_ready_updates_only_owning_start_generation():
    from bedrock_server_manager.events.operations import report_operation_stage

    service = OperationService()
    with service.scope("server.start", server_name="test") as first:
        report_operation_stage("starting")
        first.finish("started")
    with service.scope("server.start", server_name="test") as second:
        report_operation_stage("starting")
        second.finish("started")
    service.mark_ready(first.snapshot.operation_id)
    records = service.activity().recent
    assert records[0].stage == "starting"
    assert records[1].stage == "ready"
