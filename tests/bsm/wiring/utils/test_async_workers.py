"""Responsiveness and ownership at synchronous worker boundaries."""

import asyncio
import threading

import pytest


@pytest.mark.parametrize("helper", ["verify", "hash"])
async def test_password_work_is_bounded_and_does_not_block_loop(monkeypatch, helper):
    from bedrock_server_manager.web.security import auth

    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    workers = set()
    owner = threading.get_ident()

    def operation(*args):
        workers.add(threading.get_ident())
        if len(workers) == 4:
            loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return True if helper == "verify" else "hashed"

    monkeypatch.setattr(
        auth,
        "verify_password" if helper == "verify" else "get_password_hash",
        operation,
    )
    tasks = [
        asyncio.create_task(
            auth.verify_password_async("password", "hash")
            if helper == "verify"
            else auth.get_password_hash_async("password")
        )
        for _ in range(6)
    ]
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert owner not in workers
        assert len(workers) == 4
        assert all(not task.done() for task in tasks)
    finally:
        release.set()
        await asyncio.gather(*tasks)


async def test_cancelled_spool_entry_closes_file_handle(tmp_path):
    from bedrock_server_manager.backups.kernel.spool import CaptureSpool

    loop = asyncio.get_running_loop()
    opened = asyncio.Event()
    release = threading.Event()
    spool = CaptureSpool(tmp_path / "capture.spool")
    orig_enter = spool.__enter__

    def slow_enter():
        result = orig_enter()
        loop.call_soon_threadsafe(opened.set)
        assert release.wait(5)
        return result

    spool.__enter__ = slow_enter  # type: ignore[method-assign]
    task = asyncio.create_task(spool.__aenter__())
    try:
        await asyncio.wait_for(opened.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert spool.stream is None
    (tmp_path / "capture.spool").unlink()


async def test_backup_other_components_forwards_cancellation_event(
    populated_server, monkeypatch
):
    from bedrock_server_manager.backups.server import unified as backup_server

    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    received_events = []

    def fake_copy_source(source, destination, cancellation_event=None, **kwargs):
        received_events.append(cancellation_event)
        loop.call_soon_threadsafe(entered.set)
        assert cancellation_event is not None
        assert cancellation_event.wait(5)
        raise InterruptedError("Worker cancellation requested.")

    monkeypatch.setattr(backup_server, "copy_source", fake_copy_source)
    task = asyncio.create_task(
        populated_server.backups.create_snapshot(
            mode="selected", components=["server.properties"]
        )
    )
    await asyncio.wait_for(entered.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert received_events and isinstance(received_events[0], threading.Event)
    assert received_events[0].is_set()


async def test_cancelled_plugin_import_drains_and_cleans_sys_modules(
    app_context, tmp_path
):
    import sys

    plugin_dir = tmp_path / "cancel_plugins"
    plugin_dir.mkdir()
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release_Event = threading.Event()
    sys.modules["_test_cancel_sync"] = type(
        "Sync",
        (),
        {
            "signal_entered": staticmethod(
                lambda: loop.call_soon_threadsafe(entered.set)
            ),
            "release": release_Event,
        },
    )()
    try:
        plugin_file = plugin_dir / "slow_import_plugin.py"
        plugin_file.write_text(
            "import _test_cancel_sync\n"
            "from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase\n"
            "_test_cancel_sync.signal_entered()\n"
            "_test_cancel_sync.release.wait(5)\n"
            "class SlowPlugin(PluginBase):\n"
            "    version = '1.0.0'\n",
            encoding="utf-8",
        )
        pm = app_context.plugin_manager
        pm.plugin_dirs = [plugin_dir]

        task = asyncio.create_task(pm.load_plugin_by_name("slow_import_plugin"))
        await asyncio.wait_for(entered.wait(), 5)

        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert pm._lifecycle_lock.locked()

        release_Event.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert "bsm_plugins.slow_import_plugin" not in sys.modules
        assert not pm._lifecycle_lock.locked()
    finally:
        release_Event.set()
        sys.modules.pop("_test_cancel_sync", None)
        sys.modules.pop("bsm_plugins.slow_import_plugin", None)
