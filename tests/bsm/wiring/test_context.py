import pytest

from bedrock_server_manager.bedrock.server_instance import BedrockServer
from bedrock_server_manager.context import AppContext
from bedrock_server_manager.state.app_state import AppState


def test_app_context_initialization(app_context):
    assert app_context._api is None
    assert app_context._task_manager is None
    assert app_context.api is app_context.api
    assert app_context.task_manager is app_context.task_manager


async def test_app_context_load_without_prior_settings(db):
    context = AppContext()
    context._db = db
    try:
        await context.load()
        assert context.settings.get("web.port") > 0
    finally:
        await context.shutdown()


async def test_reload_preserves_persisted_settings_and_restarts_monitors(app_context):
    await app_context.settings.set("custom.integration", {"saved": True})
    app_context.resource_monitor.start()
    old_task = app_context.resource_monitor._task
    await app_context.reload()
    assert old_task.done()
    assert app_context.resource_monitor._task is not old_task
    assert app_context.settings.get("custom.integration") == {"saved": True}


def test_get_server_creates_and_caches(app_context, real_bedrock_server):
    name = real_bedrock_server.server_name
    first = app_context.get_server(name)
    assert isinstance(first, BedrockServer)
    assert app_context.get_server(name) is first


async def test_remove_running_server_stops_process_and_removes_cache(
    app_context, real_bedrock_server
):
    await real_bedrock_server.start()
    child = real_bedrock_server.process._process
    assert child is not None
    await app_context.remove_server(real_bedrock_server.server_name)
    assert child.returncode is not None
    assert real_bedrock_server.server_name not in app_context._servers
    assert (
        real_bedrock_server.server_name
        not in app_context.bedrock_process_manager.servers
    )


async def test_remove_stopped_server_removes_cache(app_context, real_bedrock_server):
    await app_context.remove_server(real_bedrock_server.server_name)
    assert real_bedrock_server.server_name not in app_context._servers


async def test_remove_nonexistent_server_is_idempotent(app_context):
    await app_context.remove_server("does_not_exist")
    await app_context.remove_server("does_not_exist")


async def test_shutdown_drains_monitors_and_persists_state(app_context):
    await app_context.settings.set("custom.shutdown", "saved")
    app_context.resource_monitor.start()
    monitor = app_context.resource_monitor._task
    await app_context.bedrock_process_manager.start()
    process_monitor = app_context.bedrock_process_manager.monitoring_task
    await app_context.shutdown()
    assert monitor.done()
    assert process_monitor.done()
    restored = AppState()
    await app_context.storage.load_state(restored)
    assert restored.settings.get("custom.shutdown") == "saved"


async def test_cancelled_shutdown_waits_for_cleanup_and_flushes(
    app_context, monkeypatch
):
    import asyncio

    entered = asyncio.Event()
    release = asyncio.Event()
    original_flush = app_context.flush

    async def flush():
        entered.set()
        await release.wait()
        await original_flush()

    await app_context.settings.set("custom.cancelled_shutdown", "saved")
    monkeypatch.setattr(app_context, "flush", flush)
    caller = asyncio.create_task(app_context.shutdown())
    await entered.wait()
    caller.cancel()
    await asyncio.sleep(0)
    assert not caller.done()
    second = asyncio.create_task(app_context.shutdown())
    await asyncio.sleep(0)
    cleanup = app_context._shutdown_task
    caller.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await caller
    await second
    assert cleanup.done()
    assert app_context.db.engine is None
    restored = AppState()
    await app_context.storage.load_state(restored)
    assert restored.settings.get("custom.cancelled_shutdown") == "saved"


@pytest.mark.parametrize("name", ["missing", "../escape", "", None])
def test_server_lookup_rejects_unknown_or_invalid_names(app_context, name):
    from bedrock_server_manager.error import (
        InvalidServerNameError,
        ResourceNotFoundError,
    )

    with pytest.raises(
        ResourceNotFoundError if name == "missing" else InvalidServerNameError
    ):
        app_context.get_server(name)
    assert name not in app_context._servers


def test_server_lookup_rechecks_properties(app_context, real_bedrock_server):
    from pathlib import Path

    from bedrock_server_manager.error import AppFileNotFoundError

    name = real_bedrock_server.server_name
    assert app_context.get_server(name)
    Path(real_bedrock_server.paths.server_properties_path).unlink()
    with pytest.raises(AppFileNotFoundError):
        app_context.get_server(name)
    assert name not in app_context.get_valid_server_names()


async def test_shutdown_keeps_dependencies_when_process_workers_cannot_drain(
    app_context, real_bedrock_server, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    process = real_bedrock_server.process
    process._run = SimpleNamespace()
    close_database = AsyncMock()
    events = app_context.events
    try:
        with monkeypatch.context() as fault:
            fault.setattr(
                process, "drain", AsyncMock(side_effect=RuntimeError("workers blocked"))
            )
            fault.setattr(app_context.db, "shutdown", close_database)
            with pytest.raises(ExceptionGroup, match="process workers remain active"):
                await app_context._shutdown_components()
            close_database.assert_not_awaited()
            assert events.accepting
    finally:
        process._run = None
