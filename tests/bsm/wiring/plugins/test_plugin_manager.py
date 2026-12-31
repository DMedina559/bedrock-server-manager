import pytest

from bedrock_server_manager.plugins.host.plugin_manager import PluginManager


def test_not_singleton(app_context):
    """Test PluginManager is not a singleton enforcing context dependency."""
    pm1 = app_context.plugin_manager
    pm2 = PluginManager(
        state=app_context.state,
        storage=app_context.storage,
        settings=app_context.settings,
        events=app_context.events,
    )
    assert pm1 is not pm2


async def test_load_and_save_config(db, app_context):
    """Test saving and loading arbitrary plugin JSON configuration dictionary mappings."""
    pm = app_context.plugin_manager

    pm.plugin_config = {
        "test_plugin_x": {
            "enabled": True,
            "version": "1.0",
            "description": "Mock description",
        }
    }

    await pm._save_config()

    # Reload from disk into fresh config dictionary
    pm.plugin_config = {}
    loaded = await pm._load_config()
    assert "test_plugin_x" in loaded
    assert loaded["test_plugin_x"]["enabled"] is True
    assert loaded["test_plugin_x"]["version"] == "1.0"


async def test_synchronize_config_with_disk(db, app_context):
    """Test synchronize configuration cleans up orphaned keys and adds loaded ones."""
    pm = app_context.plugin_manager
    # Disk discovery removes configuration entries without a plugin module.
    pm.plugin_config = {"phantom_plugin": {"enabled": True}}

    await pm._synchronize_config_with_disk()

    assert "phantom_plugin" not in pm.plugin_config


async def test_synchronize_config_preserves_app_state(db, app_context):
    """Test disk sync and _load_config do NOT reload or wipe AppState settings or user auth state."""
    from bedrock_server_manager.web.security.auth import get_jwt_secret_key

    key_before = await get_jwt_secret_key(app_context.settings)

    pm = app_context.plugin_manager
    await pm._synchronize_config_with_disk()

    key_after = await get_jwt_secret_key(app_context.settings)
    assert key_after == key_before


EVENT_PLUGIN = """
from bedrock_server_manager.plugins import PluginBase, app_event
class Listener(PluginBase):
    version = "1.0.0"
    def on_load(self):
        self.received = []
    @app_event("test:event")
    async def receive(self, *args, **kwargs):
        self.received.append((args, kwargs))
"""


async def test_load_plugins(app_context, plugin_factory):
    plugin = await plugin_factory("listener", EVENT_PLUGIN)
    assert app_context.plugin_manager.get_plugin_status("listener") == "LOADED"
    assert plugin in app_context.plugin_manager.plugins


async def test_custom_event_system(app_context, plugin_factory):
    plugin = await plugin_factory("listener", EVENT_PLUGIN)
    await app_context.events.emit(
        "test:event",
        {"kw": "val", "_triggering_plugin": "sender_plugin"},
        "arg1",
    )
    assert plugin.received == [
        (("arg1",), {"kw": "val", "_triggering_plugin": "sender_plugin"})
    ]


async def test_private_event_blocked_for_kwargs_listener(app_context, plugin_factory):
    plugin = await plugin_factory("listener", EVENT_PLUGIN)
    await app_context.events.emit(
        "test:event",
        {"secret": "internal"},
        public=False,
    )
    assert plugin.received == []


async def test_reload_plugins(app_context, plugin_factory):
    old_plugin = await plugin_factory("listener", EVENT_PLUGIN)
    manager = app_context.plugin_manager
    await manager.reload()
    assert manager.get_plugin_status("listener") == "LOADED"
    new_plugin = next(p for p in manager.plugins if p.api._plugin_name == "listener")
    assert new_plugin is not old_plugin
    await manager.events.emit("test:event", {"payload": "reloaded"})
    assert new_plugin.received == [((), {"payload": "reloaded"})]
    assert old_plugin.received == []


def test_event_owners_canonical_order():
    from types import SimpleNamespace

    from bedrock_server_manager.plugins.host.plugin_manager import PluginManager

    fake_plugin = SimpleNamespace(
        name="My Custom Display Name",
        api=SimpleNamespace(_plugin_name="my_plugin_key"),
    )
    owners = PluginManager._event_owners(fake_plugin)  # type: ignore[arg-type]
    assert owners == ("plugin:my_plugin_key", "plugin:My Custom Display Name")


def test_path_traversal_rejection(app_context):
    """Test PluginManager rejects path traversal and unsafe names in plugin discovery."""
    from pathlib import Path

    pm = app_context.plugin_manager

    assert pm._find_plugin_path("../secret") is None
    assert pm._find_plugin_path("../../etc/passwd") is None
    assert pm._find_plugin_path("foo/bar") is None
    assert pm._find_plugin_path("..") is None
    assert pm._find_plugin_path("public") is None
    assert pm._find_plugin_path("shared") is None
    assert pm._find_plugin_path("private") is None
    assert pm._find_plugin_path("credentials") is None

    plugin_root = pm.plugin_dirs[0]
    own_pkg = plugin_root / "alpha" / "static"
    other_pkg = plugin_root / "beta" / "static"
    own_data = Path(app_context.config_dir) / "plugins" / "alpha" / "static"
    other_data = Path(app_context.config_dir) / "plugins" / "beta" / "static"
    public_data = Path(app_context.config_dir) / "plugins" / "public" / "static"
    creds_root = Path(app_context.config_dir) / "credentials"
    own_creds = creds_root / "plugins" / "alpha"
    for d in (
        own_pkg,
        other_pkg,
        own_data,
        other_data,
        public_data,
        creds_root,
        own_creds,
    ):
        d.mkdir(parents=True, exist_ok=True)

    mounts = pm._validate_static_mounts(
        "alpha",
        [
            ("/alpha/pkg", own_pkg, "alpha_pkg"),
            ("/alpha/private", own_data, "alpha_private"),
            ("/alpha/public", public_data, "alpha_public"),
            ("/alpha/other_pkg", other_pkg, "alpha_other_pkg"),
            ("/alpha/other_data", other_data, "alpha_other_data"),
            ("/alpha/root", plugin_root, "alpha_root"),
            ("/alpha/creds_root", creds_root, "alpha_creds_root"),
            ("/alpha/creds", own_creds, "alpha_creds"),
        ],
    )
    assert [m[0] for m in mounts] == [
        "/alpha/pkg",
        "/alpha/private",
        "/alpha/public",
    ]


async def test_event_dispatch_app_context_sanitization(app_context, plugin_factory):
    plugin = await plugin_factory("listener", EVENT_PLUGIN)
    await app_context.plugin_manager.dispatch_event(
        plugin, "test:event", app_context=app_context, payload="data"
    )
    assert plugin.received == [((), {"payload": "data"})]


async def test_topological_dependency_sorting(app_context):
    """Test inter-plugin dependency resolution sorts in correct topological order."""
    from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

    pm = app_context.plugin_manager

    class PluginA(PluginBase):
        version = "1.0.0"

    class PluginB(PluginBase):
        version = "1.0.0"
        dependencies = ["PluginA"]

    class PluginC(PluginBase):
        version = "1.0.0"
        dependencies = ["PluginB"]

    classes = {
        "PluginC": PluginC,
        "PluginA": PluginA,
        "PluginB": PluginB,
    }

    sorted_names = pm._sort_plugin_dependencies(classes)
    assert sorted_names == ["PluginA", "PluginB", "PluginC"]


async def test_granular_plugin_lifecycle(db, app_context, tmp_path):
    """Test load_plugin_by_name, unload_plugin_by_name, enable_plugin, disable_plugin, and reload_plugin."""
    pm = app_context.plugin_manager

    plugin_dir = pm.plugin_dirs[0]
    plugin_file = plugin_dir / "sample_test_plugin.py"
    plugin_code = """
from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

class SampleTestPlugin(PluginBase):
    version = "1.0.0"
    author = "Tester"
    description = "Sample test plugin"

    async def on_load(self):
        pass

    async def on_unload(self):
        pass
"""
    plugin_file.write_text(plugin_code)

    try:
        # Enable and load
        enabled = await pm.enable_plugin("sample_test_plugin", load_immediately=True)
        assert enabled is True
        assert pm.get_plugin_status("sample_test_plugin") == "LOADED"
        assert len(pm.plugins) == 1

        # Reload
        reloaded = await pm.reload_plugin("sample_test_plugin")
        assert reloaded is True
        assert pm.get_plugin_status("sample_test_plugin") == "LOADED"

        # Disable and unload
        disabled = await pm.disable_plugin(
            "sample_test_plugin", unload_immediately=True
        )
        assert disabled is True
        assert pm.get_plugin_status("sample_test_plugin") == "DISABLED"
        assert len(pm.plugins) == 0

    finally:
        if plugin_file.exists():
            plugin_file.unlink()


def test_plugin_status_tracking(app_context):
    """Test get_plugin_status returns correct statuses."""
    pm = app_context.plugin_manager

    assert pm.get_plugin_status("nonexistent_plugin") == "UNKNOWN"

    pm.plugin_config["disabled_plugin"] = {"enabled": False, "status": "DISABLED"}
    assert pm.get_plugin_status("disabled_plugin") == "DISABLED"

    pm.plugin_config["error_plugin"] = {"enabled": True, "status": "ERROR"}
    assert pm.get_plugin_status("error_plugin") == "ERROR"


async def test_failed_load_removes_partial_instance_and_provider(app_context):
    manager = app_context.plugin_manager
    path = manager.plugin_dirs[0] / "sample.py"
    path.write_text("""
from bedrock_server_manager import PluginBase, data_provider
class FailingPlugin(PluginBase):
    version = "1.0.0"
    @data_provider("partial")
    def partial(self):
        return 1
    async def on_load(self):
        raise RuntimeError("load failed")
""")
    await app_context.plugin_service.register_or_update_plugin("sample", enabled=True)
    await manager._synchronize_config_with_disk()
    for _ in range(2):
        assert not await manager.load_plugin_by_name("sample")
        assert manager.plugins == []
        assert manager.get_plugin_status("sample") == "ERROR"
        assert app_context.connection_manager.get_data_provider("partial") is None


async def test_full_unload_removes_plugin_providers(app_context, plugin_factory):
    await plugin_factory(
        "sample",
        """
from bedrock_server_manager import PluginBase, data_provider
class Provider(PluginBase):
    version = "1.0.0"
    @data_provider("sample")
    def sample(self):
        return 1
""",
    )
    assert app_context.connection_manager.get_data_provider("sample") is not None
    await app_context.plugin_manager.unload_plugins()
    assert app_context.connection_manager.get_data_provider("sample") is None


def test_runtime_snapshot_is_typed_and_independent(app_context):
    import pytest
    from pydantic import ValidationError

    manager = app_context.plugin_manager
    manager._set_runtime_status("sample", "LOADED")
    manager.events.subscribe(
        "example", lambda **kwargs: None, owner="plugin:sample", active=False
    )
    snapshot = manager.get_plugin_runtime("sample")
    assert snapshot.loaded
    assert snapshot.registered_events == ["example"]
    snapshot.registered_events.clear()
    assert manager.get_plugin_runtime("sample").registered_events == ["example"]
    with pytest.raises(ValidationError):
        manager._set_runtime_status("sample", "INVALID")
    assert manager.get_plugin_status("sample") == "LOADED"


async def test_plugin_http_routes_follow_load_and_unload(
    app_context, running_app, admin_auth_client, plugin_factory
):
    manager = app_context.plugin_manager
    await plugin_factory(
        "sample",
        """
from fastapi import APIRouter
from bedrock_server_manager.plugins import PluginBase
class WebPlugin(PluginBase):
    version = "1.0.0"
    def on_load(self):
        router = APIRouter()
        router.add_api_route("/sample", lambda: {"ok": True}, operation_id="sample")
        self.router = router
""",
    )
    for _ in range(2):
        assert "/api/v1/ext/sample/sample" in running_app.openapi()["paths"]
        assert (await admin_auth_client.get("/api/v1/ext/sample/sample")).json() == {
            "ok": True
        }
        await manager.unload_plugins()
        assert "/api/v1/ext/sample/sample" not in running_app.openapi()["paths"]
        assert (
            await admin_auth_client.get("/api/v1/ext/sample/sample")
        ).status_code == 404
        assert not manager.plugin_fastapi_routers
        assert await manager.load_plugin_by_name("sample")


async def test_sync_plugin_loop_unload_waits_for_worker(app_context):
    import asyncio
    import threading
    from types import SimpleNamespace

    from bedrock_server_manager.foundation.concurrency import run_in_thread

    started, released = threading.Event(), threading.Event()

    def worker(cancellation_event):
        started.set()
        cancellation_event.wait()
        released.wait()

    manager = app_context.plugin_manager
    manager.plugins = [
        SimpleNamespace(name="sample", api=SimpleNamespace(_plugin_name="sample"))
    ]
    task = asyncio.create_task(run_in_thread(worker))
    manager.plugin_tasks = {"sample": [task]}
    await asyncio.to_thread(started.wait)
    unload = asyncio.create_task(manager.unload_plugins())
    await asyncio.sleep(0)
    assert not unload.done()
    released.set()
    await unload
    assert task.cancelled()
    assert not manager.plugin_tasks


async def test_bundled_plugins_load_through_dynamic_manager(
    app_context, monkeypatch, caplog
):
    """Bundled files must also work under the runtime bsm_plugins namespace."""
    import logging
    import sys
    from pathlib import Path

    from bedrock_server_manager.plugins import default as bundled_plugins

    directory = Path(bundled_plugins.__file__).parent
    names = {path.stem for path in directory.glob("*.py") if path.stem != "__init__"}
    for name in names:
        monkeypatch.delitem(sys.modules, f"bsm_plugins.{name}", raising=False)
    manager = app_context.plugin_manager
    manager.plugin_dirs = [directory]
    caplog.clear()
    await manager._synchronize_config_with_disk()
    assert set(manager._discovered_classes) == names
    for name in names:
        manager.plugin_config[name]["enabled"] = True
    await manager._save_config()
    await manager.load_plugins()
    assert {type(plugin).__module__ for plugin in manager.plugins} == {
        f"bsm_plugins.{name}" for name in names
    }
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


async def test_example_listener_logs_metadata_without_payload(
    plugin_factory, app_context, caplog
):
    import logging

    source = """from bedrock_server_manager import PluginBase, app_event


class PongPlugin(PluginBase):
    version = "2.1.0"
    permissions = []

    @app_event("ping_plugin:ping")
    async def received(self, server_name: str, **kwargs):
        self.logger.info(
            "Received ping for %s from %s",
            server_name,
            kwargs.get("_triggering_plugin", "unknown"),
        )
"""
    plugin = await plugin_factory("pong_example", source)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        await plugin.received(
            server_name="example",
            data={"message": "private payload data"},
            _triggering_plugin="example_sender",
        )
    assert "private payload data" not in caplog.text
    assert "example_sender" in caplog.text


async def test_core_content_upload_download_and_delete(admin_auth_client, app_context):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("levelname.txt", "TestWorld")
    payload = buf.getvalue()

    upload_res = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("my_world.mcworld", payload, "application/zip")},
    )
    assert upload_res.status_code == 200, upload_res.text
    assert upload_res.json()["category"] == "worlds"
    assert upload_res.json()["filename"] == "my_world.mcworld"

    dl_res = await admin_auth_client.get(
        "/api/v1/content/worlds/my_world.mcworld/download"
    )
    assert dl_res.status_code == 200
    assert dl_res.content == payload

    del_res = await admin_auth_client.delete("/api/v1/content/worlds/my_world.mcworld")
    assert del_res.status_code == 200
    assert (
        await admin_auth_client.get("/api/v1/content/worlds/my_world.mcworld/download")
    ).status_code == 404


async def test_standardized_plugin_decorators_and_attributes(
    app_context, populated_server, running_app, admin_auth_client, plugin_factory
):
    plugin = await plugin_factory(
        "modern_plugin",
        """
from fastapi import APIRouter
from pydantic import BaseModel, Field
from bedrock_server_manager import (
    PluginBase,
    ServerTargetModel,
    app_event,
    data_provider,
    diagnostic_provider,
    scheduled_task,
    target_adapter,
)


class JobOptions(BaseModel):
    step: int = Field(default=3, ge=1)


class ModernPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["servers:command", "backups:prune"]
    http_permissions = [("manage", "Manage modern plugin", ["admin"])]
    scheduled_apis = [
        {"name": "cmd", "api_method": "server.send_command", "requires_server_lock": False}
    ]

    @app_event("on_load")
    async def setup(self):
        self.calls = []
        self.router = APIRouter()
        self.router.add_api_route(
            "/modern-plugin", lambda: {"modern": True}, operation_id="modern_plugin_route"
        )
        self.api.runtime.register_api_task(
            "prune_api",
            self.api.backup_restore.prune_old_backups,
        )

    @target_adapter("regions", label="Regions")
    async def list_regions(self):
        return [{"id": "us-west", "label": "US West"}]

    @scheduled_task("custom_job", target_model=ServerTargetModel, requires_server_lock=False)
    async def run_custom(self, server_name: str, options: JobOptions, execution_context: dict):
        self.calls.append((server_name, options, execution_context["slot"]))

    @diagnostic_provider("metric")
    async def report_metric(self):
        return {"count": len(self.calls)}

    @data_provider("modern_topic")
    async def provide_topic(self):
        return {"active": True}
""",
    )

    assert "/api/v1/ext/modern_plugin/modern-plugin" in running_app.openapi()["paths"]
    assert (
        await admin_auth_client.get("/api/v1/ext/modern_plugin/modern-plugin")
    ).json() == {"modern": True}
    assert (
        "plugin:modern_plugin:manage"
        in app_context.plugin_manager.access_policy.descriptions
    )
    assert app_context.connection_manager.get_data_provider("modern_topic") is not None
    assert app_context.scheduler.tasks.available("modern_plugin:custom_job")
    assert app_context.scheduler.tasks.available("modern_plugin:cmd")
    assert app_context.scheduler.tasks.available("modern_plugin:prune_api")
    assert app_context.scheduler.targets.available("modern_plugin:regions")

    defn = app_context.scheduler.tasks.get_task_definition("modern_plugin:custom_job")
    assert defn is not None
    await app_context.scheduler._execute_target_unit(
        {"group_id": "g1", "schedule_id": "s1", "slot": "slot-a"},
        {
            "execution_id": "e1",
            "target_key": f"servers:{populated_server.server_name}",
            "target_payload": {"servers": populated_server.server_name},
            "idempotency_key": f"slot-a:servers:{populated_server.server_name}",
            "attempts": 1,
            "retry_count": 0,
        },
        {"task": "modern_plugin:custom_job", "options": {}},
        defn,
    )
    assert plugin.calls == [(populated_server.server_name, {"step": 3}, "slot-a")]

    await app_context.plugin_manager.unload_plugin_by_name("modern_plugin")
    assert not app_context.scheduler.tasks.available("modern_plugin:custom_job")
    assert not app_context.scheduler.tasks.available("modern_plugin:cmd")
    assert not app_context.scheduler.tasks.available("modern_plugin:prune_api")
    assert not app_context.scheduler.targets.available("modern_plugin:regions")
    assert app_context.connection_manager.get_data_provider("modern_topic") is None


async def test_removed_legacy_plugin_registrations_are_not_available(
    app_context, plugin_factory
):
    import pytest

    from bedrock_server_manager import PluginBase

    assert not hasattr(PluginBase, "get_fastapi_routers")
    assert not hasattr(PluginBase, "get_static_mounts")

    plugin = await plugin_factory(
        "legacy_plugin",
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase


class LegacyPlugin(PluginBase):
    version = "1.0.0"

    def get_fastapi_routers(self):
        router = APIRouter()
        router.add_api_route(
            "/legacy-plugin", lambda: {"legacy": True}, operation_id="legacy_plugin_route"
        )
        return [router]
""",
    )

    assert not app_context.plugin_manager.plugin_fastapi_routers
    for name in (
        "register_http_permission",
        "register_diagnostic_provider",
        "register_data_provider",
        "register_scheduled_task",
    ):
        with pytest.raises(AttributeError):
            getattr(plugin.api.runtime, name)


async def test_plugin_declaring_unrecognized_permission_is_rejected(
    app_context, caplog
):
    import logging

    caplog.clear()
    path = app_context.plugin_manager.plugin_dirs[0] / "typo_plugin.py"
    path.write_text("""
from bedrock_server_manager import PluginBase

class TypoPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["servers:lifecycle", "sever:command"]
""")
    await app_context.plugin_service.register_or_update_plugin(
        "typo_plugin", enabled=True
    )
    with caplog.at_level(logging.ERROR):
        await app_context.plugin_manager._synchronize_config_with_disk()
        loaded = await app_context.plugin_manager.load_plugin_by_name("typo_plugin")

    assert not loaded
    assert app_context.plugin_manager.get_plugin_status("typo_plugin") == "ERROR"
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "Unknown plugin permission scopes: sever:command" in messages


async def test_plugin_settings_evolution_prunes_dropped_fields(
    app_context, plugin_factory
):
    """Test that updating a plugin to a new schema version automatically prunes dropped fields."""
    v1_source = """
from pydantic import BaseModel, ConfigDict, Field
from bedrock_server_manager import PluginBase

class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    a: int = 1
    dropped_field: str = "old"

class PluginV1(PluginBase):
    version = "1.0.0"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    settings_model = Profile
    global_settings_model = Profile
    server_settings_model = Profile
"""
    plugin = await plugin_factory("evolving_plugin", v1_source)
    await app_context.server_service.register_or_update_server("srv1")

    # Set settings containing the field that will be dropped in v2
    await plugin.set_plugin_settings(
        {"a": 5, "dropped_field": "legacy"}, scope="plugin"
    )
    await plugin.set_plugin_settings(
        {"a": 6, "dropped_field": "legacy_global"}, scope="global"
    )
    await plugin.set_plugin_settings(
        {"a": 7, "dropped_field": "legacy_server"}, scope="server", server_name="srv1"
    )

    # Verify initial settings contain dropped_field
    assert (
        app_context.state.settings.plugin_settings["evolving_plugin"]["dropped_field"]
        == "legacy"
    )
    assert (
        app_context.state.settings.custom["evolving_plugin"]["dropped_field"]
        == "legacy_global"
    )
    assert (
        app_context.state.servers.get("srv1").custom["evolving_plugin"]["dropped_field"]
        == "legacy_server"
    )

    # Now update plugin to v2 where dropped_field is removed from all models (with extra="forbid")
    v2_source = """
from pydantic import BaseModel, ConfigDict, Field
from bedrock_server_manager import PluginBase

class ProfileV2(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    a: int = 1
    new_field: str = "default_new"

class PluginV1(PluginBase):
    version = "2.0.0"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    settings_model = ProfileV2
    global_settings_model = ProfileV2
    server_settings_model = ProfileV2
"""
    await plugin_factory("evolving_plugin", v2_source)
    await app_context.plugin_manager.reload_plugin("evolving_plugin")
    active_plugin = app_context.plugin_manager.get_plugin("evolving_plugin")

    # Verify dropped_field is completely pruned from state and database
    p_settings = app_context.state.settings.plugin_settings["evolving_plugin"]
    assert "dropped_field" not in p_settings
    assert p_settings["a"] == 5

    g_settings = app_context.state.settings.custom["evolving_plugin"]
    assert "dropped_field" not in g_settings
    assert g_settings["a"] == 6

    s_settings = app_context.state.servers.get("srv1").custom["evolving_plugin"]
    assert "dropped_field" not in s_settings
    assert s_settings["a"] == 7

    # Verify reading settings via get_plugin_settings works without ValidationError and returns clean dict
    own = await active_plugin.get_plugin_settings(scope="plugin")
    assert own == {"a": 5, "new_field": "default_new"}

    glob = await active_plugin.get_plugin_settings(scope="global")
    assert glob == {"a": 6, "new_field": "default_new"}

    srv = await active_plugin.get_plugin_settings(scope="server", server_name="srv1")
    assert srv == {"a": 7, "new_field": "default_new"}


async def test_plugin_dropped_scope_prunes_settings(app_context, plugin_factory):
    """Test that when a plugin drops a settings scope in an update, orphaned custom settings are pruned."""
    v1_source = """
from pydantic import BaseModel, ConfigDict
from bedrock_server_manager import PluginBase

class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: int = 10

class DropScopePlugin(PluginBase):
    version = "1.0.0"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    global_settings_model = Profile
    server_settings_model = Profile
"""
    plugin = await plugin_factory("drop_scope_plugin", v1_source)
    await app_context.server_service.register_or_update_server("srv2")

    await plugin.set_plugin_settings({"x": 99}, scope="global")
    await plugin.set_plugin_settings({"x": 88}, scope="server", server_name="srv2")

    assert "drop_scope_plugin" in app_context.state.settings.custom
    assert "drop_scope_plugin" in app_context.state.servers.get("srv2").custom

    # Update plugin to v2 which drops global_settings_model and server_settings_model
    v2_source = """
from bedrock_server_manager import PluginBase

class DropScopePlugin(PluginBase):
    version = "2.0.0"
    global_settings_model = None
    server_settings_model = None
"""
    await plugin_factory("drop_scope_plugin", v2_source)
    await app_context.plugin_manager.reload_plugin("drop_scope_plugin")

    # Verify orphaned global and server custom settings were pruned
    assert "drop_scope_plugin" not in app_context.state.settings.custom
    assert "drop_scope_plugin" not in app_context.state.servers.get("srv2").custom


@pytest.mark.parametrize("ownership", ["settings", "config"])
async def test_uninstalled_plugin_prunes_orphaned_settings(app_context, ownership):
    """Test that disk synchronization prunes orphaned settings from completely removed plugins."""
    # Seed orphaned plugin settings in state
    app_context.state.settings.set("plugin_settings.removed_plugin", {"foo": "bar"})
    app_context.state.settings.set("custom.removed_plugin", {"baz": "qux"})
    await app_context.server_service.register_or_update_server("srv3")
    await app_context.server_service.update_setting(
        "srv3", "custom.removed_plugin", {"srv": 1}
    )

    assert "removed_plugin" in app_context.state.settings.plugin_settings
    assert "removed_plugin" in app_context.state.settings.custom
    assert "removed_plugin" in app_context.state.servers.get("srv3").custom

    # Unrelated integration namespaces must survive the same cleanup and reload.
    await app_context.settings.set("custom.integration", {"enabled": True})
    await app_context.server_service.update_setting(
        "srv3", "custom.integration", {"enabled": True}
    )

    if ownership == "config":
        app_context.state.settings.set("plugin_settings", {})
        app_context.plugin_manager.plugin_config["removed_plugin"] = {
            "enabled": False,
            "version": "1.0.0",
        }
        await app_context.plugin_manager._save_config()

    # Synchronize with disk (where removed_plugin does not exist)
    await app_context.plugin_manager._synchronize_config_with_disk()

    # Verify orphaned settings are completely cleaned up
    assert "removed_plugin" not in app_context.state.settings.plugin_settings
    assert "removed_plugin" not in app_context.state.settings.custom
    assert "removed_plugin" not in app_context.state.servers.get("srv3").custom

    await app_context.settings.reload()
    assert app_context.settings.get("custom.integration") == {"enabled": True}
    assert app_context.state.servers.get("srv3").custom["integration"] == {
        "enabled": True
    }


def test_concrete_plugin_initialization_and_version_warning(app_context, caplog):
    import logging

    from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api
    from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

    class ValidPlugin(PluginBase):
        version = "1.2.3"

    class VersionlessPlugin(PluginBase):
        pass

    api = create_app_api("my_plugin", app_context)
    logger = logging.getLogger("test.plugin")
    with caplog.at_level(logging.DEBUG):
        plugin = ValidPlugin("my_plugin", api, logger)
    assert plugin.name == "my_plugin"
    assert plugin.api is api
    assert plugin.logger is logger
    assert plugin.version == "1.2.3"

    no_ver_api = create_app_api("no_version_plugin", app_context)
    no_ver = VersionlessPlugin("no_version_plugin", no_ver_api, logger)
    assert no_ver.version == "N/A"
    assert "missing a 'version' attribute" in caplog.text


async def test_import_failure_preserves_config_settings_and_recovers_on_repair(
    app_context, plugin_factory
):
    """Import failures keep plugin config/settings intact, mark ERROR, and recover when fixed."""
    pm = app_context.plugin_manager
    valid_v1 = """
from pydantic import BaseModel
from bedrock_server_manager import PluginBase, app_event

class OwnCfg(BaseModel):
    mode: str = "safe"

class ScopedCfg(BaseModel):
    flag: bool = False

class RepairablePlugin(PluginBase):
    version = "1.0.0"
    author = "BSM Tester"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    settings_model = OwnCfg
    global_settings_model = ScopedCfg
    server_settings_model = ScopedCfg

    def on_load(self):
        self.called = True

    @app_event("repairable:ping")
    async def on_ping(self, *args, **kwargs):
        self.called = True
"""
    plugin = await plugin_factory("repairable", valid_v1)
    await pm._synchronize_config_with_disk()
    await app_context.server_service.register_or_update_server("srv_repair")
    await plugin.set_plugin_settings({"mode": "custom"}, scope="plugin")
    await plugin.set_plugin_settings({"flag": True}, scope="global")
    await plugin.set_plugin_settings(
        {"flag": True}, scope="server", server_name="srv_repair"
    )

    plugin_path = pm.plugin_dirs[0] / "repairable.py"
    # Break the plugin with an outdated / missing import
    plugin_path.write_text(
        "from bedrock_server_manager.nonexistent_module import MissingSymbol\n",
        encoding="utf-8",
    )

    await pm.reload()
    # Repeated disk syncs (e.g., GET /api/plugins) must not drop config or settings
    await pm._synchronize_config_with_disk()

    assert "repairable" in pm.plugin_config
    assert pm.plugin_config["repairable"]["enabled"] is True
    assert pm.plugin_config["repairable"]["version"] == "1.0.0"
    assert pm.plugin_config["repairable"]["author"] == "BSM Tester"
    assert pm.get_plugin_status("repairable") == "ERROR"
    assert pm.get_plugin("repairable") is None
    assert "repairable" not in pm._discovered_classes
    assert pm.get_granted_permissions("repairable") is None
    assert pm.events.events_for_owner("plugin:repairable") == []

    # All plugin, global, and per-server settings must survive import failure
    assert app_context.state.settings.plugin_settings["repairable"] == {
        "mode": "custom"
    }
    assert app_context.state.settings.custom["repairable"] == {"flag": True}
    assert app_context.state.servers.get("srv_repair").custom["repairable"] == {
        "flag": True
    }

    # Disabling a broken plugin persists enabled=False without failing
    disabled = await pm.disable_plugin("repairable", unload_immediately=True)
    assert disabled is True
    assert pm.plugin_config["repairable"]["enabled"] is False
    assert pm.get_plugin_status("repairable") == "ERROR"

    # Repairing the file while disabled clears ERROR -> DISABLED and keeps settings
    valid_v2 = valid_v1.replace('version = "1.0.0"', 'version = "1.1.0"')
    plugin_path.write_text(valid_v2, encoding="utf-8")
    await pm._synchronize_config_with_disk()
    assert pm.get_plugin_status("repairable") == "DISABLED"
    assert pm.plugin_config["repairable"]["version"] == "1.1.0"

    # Re-enabling loads cleanly with preserved settings
    assert await pm.enable_plugin("repairable", load_immediately=True) is True
    assert pm.get_plugin_status("repairable") == "LOADED"
    repaired = pm.get_plugin("repairable")
    assert repaired is not None
    assert await repaired.get_plugin_settings(scope="plugin") == {"mode": "custom"}
    assert await repaired.get_plugin_settings(scope="global") == {"flag": True}
    assert await repaired.get_plugin_settings(
        scope="server", server_name="srv_repair"
    ) == {"flag": True}

    # Actually deleting the plugin artifact from disk prunes config and settings
    await pm.unload_plugin_by_name("repairable")
    plugin_path.unlink()
    await pm._synchronize_config_with_disk()
    assert "repairable" not in pm.plugin_config
    assert "repairable" not in app_context.state.settings.plugin_settings
    assert "repairable" not in app_context.state.settings.custom
    assert "repairable" not in app_context.state.servers.get("srv_repair").custom


async def test_unload_retains_plugin_with_cancellation_resistant_task(
    app_context, plugin_factory
):
    import asyncio

    import pytest

    await plugin_factory(
        "draining_plugin",
        """
from bedrock_server_manager import PluginBase
class DrainingPlugin(PluginBase):
    version = "1.0.0"
""",
    )
    manager = app_context.plugin_manager
    await app_context.settings.set("lifecycle.plugin_timeout_seconds", 0.05)
    release = asyncio.Event()
    started = asyncio.Event()

    async def resistant_task():
        started.set()
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass

    worker = asyncio.create_task(resistant_task())
    manager.plugin_tasks.setdefault("draining_plugin", []).append(worker)
    await started.wait()
    try:
        with pytest.raises(TimeoutError, match="tasks did not drain"):
            await manager.unload_plugin_by_name("draining_plugin")
        assert manager.get_plugin("draining_plugin") is not None
        assert manager.has_pending_plugin_tasks
    finally:
        release.set()
        await worker
    assert await manager.unload_plugin_by_name("draining_plugin")
    assert manager.get_plugin("draining_plugin") is None
