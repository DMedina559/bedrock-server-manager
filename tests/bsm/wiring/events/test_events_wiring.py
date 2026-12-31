"""BSM wiring tests for EventBus, plugin namespaces, and runtime restart."""

import asyncio

import pytest
from pydantic import BaseModel


class PublisherOnly:
    """Expose no context, registry, plugin manager, or transport."""

    def __init__(self, bus):
        self._bus = bus

    @property
    def accepting(self):
        return self._bus.accepting

    async def emit(self, *args, **kwargs):
        return await self._bus.emit(*args, **kwargs)


async def test_plugin_namespace_registration_and_reload_cleanup(
    app_context, plugin_factory
):
    plugin = await plugin_factory(
        "typed_events",
        """
from pydantic import BaseModel
from bedrock_server_manager.plugins import PluginBase
class Payload(BaseModel):
    count: int
class Events(PluginBase):
    version = "1.0.0"

    def on_load(self):
        self.received = []
        self.api.events.define("typed_events:changed", Payload)
        self.api.events.listen("typed_events:changed", self.changed)
    async def changed(self, count, **kwargs):
        self.received.append(count)
""",
    )
    stale_api = plugin.api
    result = await plugin.api.events.emit("typed_events:changed", count=2)
    assert result.status == "completed" and plugin.received == [2]
    assert (
        app_context.events.registry.definition("typed_events:changed").owner
        == "plugin:typed_events"
    )
    with pytest.raises(ValueError):
        await plugin.api.events.emit("before_server_start", server_name="example")
    await app_context.plugin_manager.unload_plugin_by_name("typed_events")
    assert not app_context.events.registry.declared("typed_events:changed")
    assert await app_context.plugin_manager.load_plugin_by_name("typed_events")
    with pytest.raises(RuntimeError):
        stale_api.events.listen("typed_events:changed", lambda **kwargs: None)
    with pytest.raises(RuntimeError):
        await stale_api.events.emit("typed_events:changed", count=4)


async def test_core_status_and_player_events_do_not_use_api_facade(
    app_context, real_bedrock_server, monkeypatch
):
    from bedrock_server_manager.context import AppContext
    from bedrock_server_manager.events.builtin.player import (
        PlayerSnapshot,
        publish_player_snapshot,
    )

    monkeypatch.setattr(
        AppContext,
        "api",
        property(
            lambda self: (_ for _ in ()).throw(
                AssertionError("Core event used API facade")
            )
        ),
    )
    seen = []
    app_context.events.subscribe(
        "*", lambda event: seen.append(event), observer=True, owner="test"
    )
    await real_bedrock_server.set_status_in_config("STOPPED")
    await publish_player_snapshot(
        app_context.events,
        PlayerSnapshot(
            server_name=real_bedrock_server.server_name, player_count=0, players=[]
        ),
    )
    assert [event.name for event in seen] == [
        "before_server_status_change",
        "after_server_status_change",
        "after_server_players_change",
    ]
    assert seen[0].correlation_id == seen[1].correlation_id
    assert seen[2].data["result"]["player_count"] == 0


async def test_constructor_failure_removes_listener_and_payload_definitions(
    app_context,
):
    directory = app_context.plugin_manager.plugin_dirs[0]
    (directory / "broken_events.py").write_text("""
from pydantic import BaseModel
from bedrock_server_manager.plugins import PluginBase
class Payload(BaseModel):
    value: int
class Broken(PluginBase):
    version = "1.0.0"
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.api.events.define("broken_events:changed", Payload)
        self.api.events.listen("broken_events:changed", lambda **kwargs: None)
        raise RuntimeError("Constructor failed")
""")
    await app_context.plugin_service.register_or_update_plugin(
        "broken_events", enabled=True
    )
    assert not await app_context.plugin_manager.load_plugin_by_name("broken_events")
    assert not app_context.events.registry.declared("broken_events:changed")
    assert not app_context.events.events_for_owner("plugin:broken_events")


async def test_plugin_helpers_receive_private_events_and_cancel_on_unload(
    app_context, plugin_factory
):
    plugin = await plugin_factory(
        "private_events",
        """
from pydantic import BaseModel
from bedrock_server_manager.plugins import PluginBase
class Payload(BaseModel):
    value: int
class Private(PluginBase):
    version = "1.0"
    def on_load(self):
        self.api.events.define("private_events:changed", Payload, public=False)
""",
    )
    seen = []
    plugin.api.events.once(
        "private_events:changed", lambda **data: seen.append(data["value"])
    )
    waiter = asyncio.create_task(
        plugin.api.events.wait_for(
            "private_events:changed", predicate=lambda **data: data["value"] == 2
        )
    )
    await asyncio.sleep(0)
    await plugin.api.events.emit("private_events:changed", value=1)
    await plugin.api.events.emit("private_events:changed", value=2)
    assert (await waiter)["value"] == 2
    assert seen == [1]
    waiter = asyncio.create_task(plugin.api.events.wait_for("private_events:changed"))
    await asyncio.sleep(0)
    await app_context.plugin_manager.unload_plugin_by_name("private_events")
    with pytest.raises(asyncio.CancelledError):
        await waiter


async def test_status_configuration_needs_only_publisher(
    real_bedrock_server, app_context
):
    assert not hasattr(real_bedrock_server, "app_context")
    result = await real_bedrock_server.configuration.set_status(
        "TEST_STATUS", PublisherOnly(app_context.events)
    )
    assert result.new_status == "TEST_STATUS"
    assert await real_bedrock_server.get_status_from_config() == "TEST_STATUS"


async def test_native_capabilities_remain_bound_to_original_bus_after_runtime_restart(
    app_context, plugin_factory
):
    old = await plugin_factory(
        "restart_events",
        """
from bedrock_server_manager.plugins import PluginBase
class Restart(PluginBase):
    version = "1.0"
""",
    )
    stale = old.api
    original = app_context.events
    await app_context.shutdown()
    await app_context.load()
    await app_context.plugin_manager.load_plugins()
    assert app_context.events is not original
    assert app_context.events.owner_generation("plugin:restart_events") == 1
    for operation in (
        lambda: stale.events.listen("restart_events:test", lambda **data: None),
        lambda: stale.events.once("restart_events:test", lambda **data: None),
        lambda: stale.events.diagnostics(),
    ):
        with pytest.raises(RuntimeError):
            operation()
    with pytest.raises(RuntimeError):
        await stale.events.emit("restart_events:test")
    with pytest.raises(RuntimeError):
        await stale.events.wait_for("restart_events:test", timeout=0.01)
    current = next(
        plugin
        for plugin in app_context.plugin_manager.plugins
        if plugin.api._plugin_name == "restart_events"
    )

    class EmptyPayload(BaseModel):
        pass

    current.api.events.define("restart_events:test", EmptyPayload)
    assert (await current.api.events.emit("restart_events:test")).status == "completed"


async def test_reload_waits_for_old_sync_generation(app_context, plugin_factory):
    import threading

    plugin = await plugin_factory(
        "draining_events",
        """
from bedrock_server_manager.plugins import PluginBase
class Draining(PluginBase):
    version = "1.0"
""",
    )
    release, cancelled = threading.Event(), threading.Event()
    owner = "plugin:draining_events"
    bus = app_context.events
    bus.options.listener_timeout_seconds = 0.02
    await app_context.settings.set("lifecycle.plugin_timeout_seconds", 0.02)

    def worker(*, cancellation_event):
        cancellation_event.wait(5)
        cancelled.set()
        release.wait(5)

    plugin.api.events.listen("draining", worker)
    try:
        await bus.emit("draining")
        assert not await app_context.plugin_manager.reload_plugin("draining_events")
        assert cancelled.is_set()
        assert (
            app_context.plugin_manager.get_plugin_status("draining_events") == "ERROR"
        )
        assert not await app_context.plugin_manager.load_plugin_by_name(
            "draining_events"
        )
        assert bus.owner_generation(owner) == 1
    finally:
        release.set()
    await bus.drain_owner(owner, 2)
    assert await app_context.plugin_manager.load_plugin_by_name("draining_events")
    assert bus.owner_generation(owner) == 2
