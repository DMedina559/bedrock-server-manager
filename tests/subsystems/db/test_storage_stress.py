"""
Stress and release-validation test suite for Storage and AppState concurrency, state isolation,
persistence failure recovery, cancellation, and event notification ordering.
"""

import asyncio
from unittest.mock import patch

import pytest
from sqlalchemy.exc import OperationalError

from bedrock_server_manager.db.storage import Storage
from bedrock_server_manager.error import StorageError
from bedrock_server_manager.state import (
    AppState,
    PluginInfoState,
    ServerConfigState,
    UserInfoState,
)


async def test_concurrent_mutations_stress(db, tmp_path):
    """
    Simulates concurrent task updates across settings, servers, plugins, and users with overlapping flushes.
    Verifies that no state is lost, dirty flags are correctly cleared, and reloaded state equals final state.
    """
    storage = Storage(db=db, data_dir=str(tmp_path / "data"))
    state = AppState()
    await storage.load_state(state)

    num_entities = 5
    for i in range(num_entities):
        state.servers.set(
            ServerConfigState(server_name=f"server_{i}", status="STOPPED")
        )
        state.plugins.set(PluginInfoState(plugin_name=f"plugin_{i}", enabled=False))
        state.users.set(UserInfoState(username=f"user_{i}", role="user"))
    await storage.flush(state)
    assert not state.is_dirty()

    num_tasks = 8

    async def worker(worker_id: int):
        for step in range(3):
            target_type = (worker_id + step) % 4
            target_idx = (worker_id + step) % num_entities

            if target_type == 0:
                srv_name = f"server_{target_idx}"
                async with state.servers.get_lock(srv_name):
                    srv = state.servers.get(srv_name)
                    if srv:
                        srv.status = f"STATUS_{worker_id}_{step}"
                        srv.custom = {"worker": worker_id}
                        state.servers.set(srv)
            elif target_type == 1:
                p_name = f"plugin_{target_idx}"
                async with state.plugins.get_lock(p_name):
                    p = state.plugins.get(p_name)
                    if p:
                        p.enabled = worker_id % 2 == 0
                        p.version = f"1.0.{worker_id}"
                        state.plugins.set(p)
            elif target_type == 2:
                u_name = f"user_{target_idx}"
                async with state.users.get_lock(u_name):
                    u = state.users.get(u_name)
                    if u:
                        u.theme = f"theme_{worker_id}"
                        state.users.set(u)
            else:
                async with state.settings.get_lock("global"):
                    state.settings.set("retention.backups", worker_id)

            await storage.flush(state)

    tasks = [asyncio.create_task(worker(i)) for i in range(num_tasks)]
    await asyncio.gather(*tasks)

    # Final flush to ensure all pending changes are written
    await storage.flush(state)
    assert not state.is_dirty()

    # Capture expected in-memory values before reloading from DB (ignoring DB-assigned IDs)
    expected_servers = {
        f"server_{i}": state.servers.get(f"server_{i}").model_dump(exclude={"id"})
        for i in range(num_entities)
    }
    expected_plugins = {
        f"plugin_{i}": state.plugins.get(f"plugin_{i}").model_dump(exclude={"id"})
        for i in range(num_entities)
    }
    expected_users = {
        f"user_{i}": state.users.get(f"user_{i}").model_dump(exclude={"id"})
        for i in range(num_entities)
    }
    expected_retention = state.settings.retention.backups

    # Reload into fresh state and compare DB persisted values with in-memory state
    reloaded_state = AppState()
    await storage.load_state(reloaded_state)

    for i in range(num_entities):
        s_name = f"server_{i}"
        assert (
            reloaded_state.servers.get(s_name).model_dump(exclude={"id"})
            == expected_servers[s_name]
        )

        p_name = f"plugin_{i}"
        assert (
            reloaded_state.plugins.get(p_name).model_dump(exclude={"id"})
            == expected_plugins[p_name]
        )

        u_name = f"user_{i}"
        assert (
            reloaded_state.users.get(u_name).model_dump(exclude={"id"})
            == expected_users[u_name]
        )

    assert reloaded_state.settings.retention.backups == expected_retention


async def test_concurrent_flushes_are_safe(db, tmp_path):
    """
    Verifies that multiple concurrent storage.flush() calls execute safely via Storage._flush_lock
    without race conditions or redundant overlapping database errors.
    """
    storage = Storage(db=db, data_dir=str(tmp_path / "data"))
    state = AppState()
    await storage.load_state(state)

    srv = ServerConfigState(server_name="concurrent_flush_srv", status="STARTING")
    state.servers.set(srv)
    assert state.is_dirty()

    await asyncio.gather(
        storage.flush(state),
        storage.flush(state),
        storage.flush(state),
    )

    assert not state.is_dirty()

    reloaded = AppState()
    await storage.load_state(reloaded)
    assert reloaded.servers.get("concurrent_flush_srv").status == "STARTING"


async def test_mutation_during_write_preserves_dirty_flag(db, tmp_path):
    """
    Verifies that if a concurrent task mutates state while DB write is in progress,
    the post-write snapshot comparison detects the mismatch and keeps the entity dirty.
    """
    storage = Storage(db=db, data_dir=str(tmp_path / "data"))
    state = AppState()
    await storage.load_state(state)

    srv = ServerConfigState(server_name="racing_server", status="STOPPED")
    state.servers.set(srv)
    await storage.flush(state)
    assert not state.is_dirty()

    # Mutate state once
    srv.status = "STARTING"
    state.servers.set(srv)
    assert "racing_server" in state.servers.dirty_servers

    original_save_server = storage.server_repo.save_server
    save_started = asyncio.Event()
    mutator_acquired = asyncio.Event()
    mutator_done = asyncio.Event()

    async def slow_save_server(session, server_cfg):
        save_started.set()
        await asyncio.wait_for(mutator_done.wait(), timeout=5)
        return await original_save_server(session, server_cfg)

    async def concurrent_mutator():
        await save_started.wait()
        async with state.servers.get_lock("racing_server"):
            mutator_acquired.set()
            updated_srv = state.servers.get("racing_server")
            updated_srv.status = "RUNNING"
            state.servers.set(updated_srv)
        mutator_done.set()

    with patch.object(storage.server_repo, "save_server", side_effect=slow_save_server):
        flush_task = asyncio.create_task(storage.flush(state))
        mutator_task = asyncio.create_task(concurrent_mutator())

        await asyncio.gather(flush_task, mutator_task)

    assert mutator_acquired.is_set()
    # "racing_server" must remain dirty with status "RUNNING" because state changed during DB write
    assert "racing_server" in state.servers.dirty_servers
    assert state.servers.get("racing_server").status == "RUNNING"

    # Secondary flush saves "RUNNING" and clears dirty
    await storage.flush(state)
    assert not state.is_dirty()

    reloaded = AppState()
    await storage.load_state(reloaded)
    assert reloaded.servers.get("racing_server").status == "RUNNING"


async def test_persistence_failure_retries_and_recovery(db, tmp_path):
    """
    Tests that database lock/busy errors trigger exponential backoff retries and rollback in storage.transaction(),
    and persistent non-retryable failures leave specific dirty keys marked dirty until a successful retry flush.
    """
    storage = Storage(db=db, data_dir=str(tmp_path / "data"))
    state = AppState()
    await storage.load_state(state)

    state.settings.set("retention.downloads", 42)
    assert state.settings.is_dirty

    fail_count = 0

    original_session_manager = db.session_manager

    class MockSessionManager:
        def __init__(self, real_sm):
            self.real_sm = real_sm

        async def __aenter__(self):
            session = await self.real_sm.__aenter__()
            original_commit = session.commit

            async def failing_commit():
                nonlocal fail_count
                if fail_count < 2:
                    fail_count += 1
                    raise OperationalError(
                        "database is locked", params={}, orig=Exception("locked")
                    )
                return await original_commit()

            session.commit = failing_commit
            return session

        async def __aexit__(self, exc_type, exc, tb):
            return await self.real_sm.__aexit__(exc_type, exc, tb)

    with patch.object(
        db,
        "session_manager",
        side_effect=lambda: MockSessionManager(original_session_manager()),
    ):
        await storage.flush(state)

    assert fail_count == 2
    assert not state.is_dirty()

    # Verify persistent error leaves settings dirty
    state.settings.set("retention.downloads", 99)
    assert state.settings.is_dirty

    async def permanent_failure_save(session, settings_dict):
        raise OperationalError(
            "disk I/O error", params={}, orig=Exception("disk error")
        )

    with patch.object(
        storage.settings_repo, "save_settings", side_effect=permanent_failure_save
    ):
        with pytest.raises(StorageError):
            await storage.flush(state)

    assert state.settings.is_dirty

    # Recovery flush without mocks
    await storage.flush(state)
    assert not state.is_dirty()

    reloaded = AppState()
    await storage.load_state(reloaded)
    assert reloaded.settings.retention.downloads == 99


async def test_task_cancellation_during_persistence_or_locking(db, tmp_path):
    """
    Verifies lock state, dirty set tracking, and lock reuse recovery when tasks waiting on locks or persistence are cancelled.
    """
    storage = Storage(db=db, data_dir=str(tmp_path / "data"))
    state = AppState()
    await storage.load_state(state)

    srv = ServerConfigState(server_name="cancelled_srv", status="STOPPED")
    state.servers.set(srv)
    await storage.flush(state)

    # Test cancellation while waiting for a lock
    lock = state.servers.get_lock("cancelled_srv")
    await lock.acquire()

    waiter_started = asyncio.Event()

    async def lock_waiter():
        waiter_started.set()
        async with lock:
            pass

    waiter_task = asyncio.create_task(lock_waiter())
    await waiter_started.wait()
    await asyncio.sleep(0)
    assert not waiter_task.done()

    waiter_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter_task

    lock.release()
    assert not lock.locked()

    # Test cancellation during DB save and lock reuse recovery
    srv.status = "CHANGING"
    state.servers.set(srv)
    save_entered = asyncio.Event()

    async def hanging_save(session, server_cfg):
        save_entered.set()
        await asyncio.sleep(10)

    with patch.object(storage.server_repo, "save_server", side_effect=hanging_save):
        flush_task = asyncio.create_task(storage.flush(state))
        await asyncio.wait_for(save_entered.wait(), timeout=5)
        flush_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await flush_task

    assert "cancelled_srv" in state.servers.dirty_servers

    # Clean flush completes cleanly within timeout proving lock/session recovery
    await asyncio.wait_for(storage.flush(state), timeout=1.0)
    assert not state.is_dirty()


async def test_failed_commit_preserves_all_dirty_records(db, tmp_path):
    from unittest.mock import AsyncMock

    from sqlalchemy.ext.asyncio import AsyncSession

    storage = Storage(db, str(tmp_path))
    state = await storage.load_state()
    state.settings.set("custom_value", 1)
    state.servers.set(ServerConfigState(server_name="server"))
    state.plugins.set(PluginInfoState(plugin_name="plugin"))
    state.users.set(UserInfoState(username="user"))
    with patch.object(
        AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("Failure"))
    ):
        with pytest.raises(StorageError):
            await storage.flush(state)
    assert state.settings.is_dirty
    assert state.servers.is_dirty
    assert state.plugins.is_dirty
    assert state.users.is_dirty
    await storage.flush(state)
    assert not state.is_dirty()
    loaded = await storage.load_state()
    assert loaded.servers.get("server") is not None
    assert loaded.plugins.get("plugin") is not None
    assert loaded.users.get("user") is not None


async def test_reload_preserves_pending_updates(db, tmp_path):
    storage = Storage(db, str(tmp_path))
    state = await storage.load_state()
    state.settings.set("pending", 1)
    state.servers.set(ServerConfigState(server_name="pending", status="RUNNING"))
    await storage.load_state(state)
    assert state.settings.get("pending") == 1
    assert state.servers.get("pending").status == "RUNNING"
    assert state.is_dirty()
    await storage.flush(state)
    loaded = await storage.load_state()
    assert loaded.settings.get("pending") == 1
    assert loaded.servers.get("pending").status == "RUNNING"
