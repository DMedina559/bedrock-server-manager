"""Standalone tests for Diagnostics core, health rules, and failure handling."""

import asyncio
import time

import pytest

from bedrock_server_manager.diagnostics.history import DiagnosticHistoryStore
from bedrock_server_manager.diagnostics.models import DiagnosticOptions, PluginValues
from bedrock_server_manager.diagnostics.service import Diagnostics


async def test_history_survives_restart_and_retains_only_bounded_metadata(db):
    options = DiagnosticOptions(history_limit=2)
    history = DiagnosticHistoryStore(db, options)
    service = Diagnostics(history, options)
    history.start()
    for index in range(3):
        service.record(
            "storage",
            "transaction",
            started=time.monotonic(),
            error=RuntimeError("password=SECRET"),
        )
    await history.queue.join()
    previous_instance = service.instance_id
    await service.close()
    restarted = DiagnosticHistoryStore(db, options)
    result = await restarted.read(instance_id=previous_instance)
    assert result.available and len(result.records) == 2
    assert all(record.instance_id == previous_instance for record in result.records)
    assert "SECRET" not in result.model_dump_json()
    assert any(record.error_type == "RuntimeError" for record in result.records)
    await restarted.close()


async def test_slow_and_broken_plugin_providers_do_not_hide_other_sections(db):
    options = DiagnosticOptions(provider_timeout_seconds=0.01)
    service = Diagnostics(DiagnosticHistoryStore(db, options), options)
    service.start()
    calls = 0
    release = asyncio.Event()

    async def slow():
        nonlocal calls
        calls += 1
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass
        return PluginValues(values={"queued": 1})

    async def healthy():
        return PluginValues(values={"queued": 2})

    async def broken():
        raise RuntimeError("SECRET")

    service.register("plugin:demo:slow", slow, owner="plugin:demo")
    service.register("plugin:other:healthy", healthy, owner="plugin:other")
    service.register("plugin:other:broken", broken, owner="plugin:other")
    try:
        for _ in range(2):
            result = await service.snapshot()
            sections = {section.name: section for section in result.sections}
            assert sections["plugin:demo:slow"].status == "unavailable"
            assert sections["plugin:other:healthy"].data.values["queued"] == 2
            assert sections["plugin:other:broken"].status == "unavailable"
            assert "SECRET" not in result.model_dump_json()
        assert calls == 1
        assert service.provider_timeouts == 1
        await service.history.queue.join()
        timeout_records = await service.history.read(code="provider_timeout")
        assert len(timeout_records.records) == 1
        service.remove_owner("plugin:demo")
        with pytest.raises(ValueError, match="draining"):
            service.register("plugin:demo:slow", healthy, owner="plugin:demo")
        with pytest.raises(ValueError, match="owner"):
            service.register("plugin:other:stolen", healthy, owner="plugin:demo")
    finally:
        release.set()
        await asyncio.sleep(0)
        await service.close()


async def test_database_failure_does_not_break_recording_or_collection(db, monkeypatch):
    options = DiagnosticOptions(queue_limit=1)
    store = DiagnosticHistoryStore(db, options)
    service = Diagnostics(store, options)
    service.record("storage", "transaction", started=time.monotonic())
    service.record("storage", "transaction", started=time.monotonic())
    assert store.dropped == 1

    async def fail(record):
        raise RuntimeError("SECRET")

    monkeypatch.setattr(store, "_write", fail)
    store.start()
    await store.queue.join()
    assert (await service.snapshot()).persistence.write_failures == 1
    assert store.dropped == 2
    observation = (await service.snapshot()).persistence
    assert observation.last_error_type == "RuntimeError"
    assert (await service.snapshot()).collection.status == "degraded"
    await service.close()


async def test_transient_failure_has_finite_attempts_and_one_drop(db, monkeypatch):
    store = DiagnosticHistoryStore(db, DiagnosticOptions())
    service = Diagnostics(store, store.options)
    calls = 0

    async def fail(record):
        nonlocal calls
        calls += 1
        raise TimeoutError

    monkeypatch.setattr(store, "_write", fail)
    store.start()
    try:
        service.record("storage", "bounded-retry", started=time.monotonic())
        await asyncio.wait_for(store.queue.join(), 5)
        assert calls == 3 and store.write_failures == 3
        assert store.dropped == 1 and store.last_error_type == "TimeoutError"
    finally:
        await store.close()


def test_retry_classification_distinguishes_locks_from_invalid_sql():
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from bedrock_server_manager.diagnostics import history as module

    busy = sqlite3.OperationalError("busy")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    assert module.retryable_write(OperationalError("query", {}, busy))
    invalid = sqlite3.OperationalError("no such table")
    invalid.sqlite_errorcode = sqlite3.SQLITE_ERROR
    assert not module.retryable_write(OperationalError("query", {}, invalid))
    assert not module.retryable_write(RuntimeError("invalid record"))


def test_tasks_health_rule_evaluations():
    from bedrock_server_manager.diagnostics.health import evaluate_health
    from bedrock_server_manager.diagnostics.models import (
        DiagnosticOptions,
        TasksDiagnostics,
    )

    options = DiagnosticOptions()

    healthy_tasks = TasksDiagnostics(
        active=2,
        capacity=10,
        concurrency_limit=5,
        accepting=True,
        counts_by_status={"running": 2},
    )
    status, issues = evaluate_health(healthy_tasks, options)
    assert status == "ok"
    assert issues == []

    not_accepting = TasksDiagnostics(
        active=0,
        capacity=10,
        accepting=False,
        counts_by_status={},
    )
    status, issues = evaluate_health(not_accepting, options)
    assert status == "degraded"
    assert any(i.code == "tasks_not_accepting" for i in issues)

    at_capacity = TasksDiagnostics(
        active=5,
        capacity=10,
        concurrency_limit=5,
        accepting=True,
        counts_by_status={"running": 5},
    )
    status, issues = evaluate_health(at_capacity, options)
    assert status == "degraded"
    assert any(i.code == "task_capacity_reached" for i in issues)


def test_backups_health_rule_evaluations():
    from bedrock_server_manager.diagnostics.health import evaluate_health
    from bedrock_server_manager.diagnostics.models import (
        BackupsDiagnostics,
        DiagnosticOptions,
    )

    options = DiagnosticOptions()

    # Fresh install: server exists, 0 archives, no failures -> ok
    fresh = BackupsDiagnostics(
        servers=1,
        archives=0,
        total_bytes=0,
        failed=0,
        missing_keys=0,
        destination_failures=0,
        without_backup=1,
    )
    status, issues = evaluate_health(fresh, options)
    assert status == "ok"
    assert issues == []

    # Failure present -> degraded
    failed = BackupsDiagnostics(
        servers=1,
        archives=1,
        total_bytes=1000,
        failed=1,
        missing_keys=0,
        destination_failures=0,
        without_backup=0,
    )
    status, issues = evaluate_health(failed, options)
    assert status == "degraded"
    assert any(i.code == "backup_attention" for i in issues)

    # Some servers have backups, some don't -> degraded (backup_missing)
    missing = BackupsDiagnostics(
        servers=2,
        archives=5,
        total_bytes=5000,
        failed=0,
        missing_keys=0,
        destination_failures=0,
        without_backup=1,
    )
    status, issues = evaluate_health(missing, options)
    assert status == "degraded"
    assert any(i.code == "backup_missing" for i in issues)
