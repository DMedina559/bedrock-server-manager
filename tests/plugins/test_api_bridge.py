from pathlib import Path

import pytest

from bedrock_server_manager.models.settings import (
    GetGlobalSettingRequest,
    SetCustomGlobalSettingRequest,
)
from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api


async def test_plugin_api_calls_real_settings_and_persistence(
    app_context, plugin_factory
):
    plugin = await plugin_factory(
        "test_plugin",
        "from bedrock_server_manager import PluginBase\nclass Probe(PluginBase):\n    version = '1.0'\n    permissions = ['settings:read', 'settings:manage']\n",
    )
    api = plugin.api
    response = await api.settings.set_custom_global_setting(
        SetCustomGlobalSettingRequest(key="bridge", value={"saved": True})
    )
    assert response.status == "success"
    await app_context.settings.reload()
    response = await api.settings.get_global_setting(
        GetGlobalSettingRequest(key="custom.bridge")
    )
    assert response.value == {"saved": True}

    with pytest.raises(PermissionError):
        await api.settings.get_global_setting(
            GetGlobalSettingRequest(key="paths.servers")
        )
    all_settings = await api.settings.get_all_global_settings({})
    assert "paths" not in all_settings.settings

    await api.runtime.write_plugin_file("private.json", {"owner": "test_plugin"})
    assert await api.runtime.read_plugin_file("private.json") == {
        "owner": "test_plugin"
    }
    await api.runtime.write_plugin_file("shared.json", {"shared": 1}, scope="public")
    other_api = create_app_api("other_plugin", app_context)
    assert await other_api.runtime.read_plugin_file("shared.json", scope="public") == {
        "shared": 1
    }
    private_dir = await api.runtime.get_plugin_data_path()
    public_dir = await api.runtime.get_plugin_data_path(scope="public")
    assert private_dir.name == "test_plugin"
    assert private_dir.parent.name == "plugins"
    assert public_dir.name == "public"
    assert public_dir.parent.name == "plugins"


async def test_plugin_api_delivers_actual_events(app_context, plugin_factory):
    plugin = await plugin_factory(
        "listener",
        "from bedrock_server_manager import PluginBase\nclass Listener(PluginBase):\n    version = '1.0'\n",
    )
    api = plugin.api
    received = []

    async def listener(*args, **kwargs):
        received.append((args, kwargs))

    from pydantic import BaseModel

    class Payload(BaseModel):
        key: str

    api.events.define("listener:integration_event", Payload)
    api.events.listen("listener:integration_event", listener)
    await api.events.emit("listener:integration_event", key="value")
    assert len(received) == 1
    assert received[0][0] == ()
    assert received[0][1]["key"] == "value"
    assert received[0][1]["_triggering_plugin"] == "listener"


def test_plugin_api_describes_actual_registry(app_context):
    api = create_app_api("test_plugin", app_context)
    descriptions = api.list_available_apis()
    assert any(item["name"] == "start_server" for item in descriptions)
    for description in descriptions:
        assert all(
            item["name"] not in {"app_context", "plugin_name"}
            for item in description["parameters"]
        )


def test_unregistered_api_is_not_exposed(app_context):
    api = create_app_api("test_plugin", app_context)
    with pytest.raises(AttributeError):
        api.nonexistent_api()


async def test_plugin_cannot_supply_runtime_dependencies(app_context):
    api = create_app_api("test_plugin", app_context)
    with pytest.raises(TypeError, match="injected"):
        await api.settings.get_global_setting(
            {"key": "web.port"}, app_context=app_context
        )


async def test_runtime_lifecycle_positional_options_match_protocol(
    app_context, real_bedrock_server, plugin_factory
):
    plugin = await plugin_factory(
        "example",
        "from bedrock_server_manager import PluginBase\nclass Example(PluginBase):\n    version = '1.0'\n    permissions = ['servers:lifecycle']\n",
    )
    api = plugin.api
    async with api.runtime.server_lifecycle_manager(
        real_bedrock_server.server_name, False, False
    ):
        pass
    assert not await real_bedrock_server.is_running()
    with pytest.raises(TypeError):
        api.runtime.server_lifecycle_manager("server", False, app_context=app_context)


@pytest.mark.parametrize("value", [None, False, 0, ""])
async def test_plugin_settings_preserve_falsy_values(app_context, value):
    import logging

    from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

    plugin = PluginBase(
        "settings",
        create_app_api("settings", app_context),
        logging.getLogger("test.plugin"),
    )
    result = await plugin.set_plugin_setting("key", value)
    assert result.status == "success"
    assert await plugin.get_plugin_setting("key", default="fallback") == (
        "fallback" if value is None else value
    )
    await app_context.storage.load_state(app_context.state)
    assert await plugin.get_plugin_setting("key", default="fallback") == (
        "fallback" if value is None else value
    )


async def test_plugin_task_bridge_runs_actual_server_api(
    app_context, real_bedrock_server, wait_for_task
):
    import logging

    from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

    class AutostartPlugin(PluginBase):
        permissions = ["servers:lifecycle"]

    plugin = AutostartPlugin(
        "autostart",
        create_app_api("autostart", app_context),
        logging.getLogger("test"),
    )
    app_context.plugin_manager.plugins.append(plugin)
    api = plugin.api
    task_id = await api.runtime.run_task(
        api.server.start,
        request={"server_name": real_bedrock_server.server_name},
        username="System (Autostart)",
    )
    snapshot = await wait_for_task(app_context, task_id)
    assert snapshot.result["server_name"] == real_bedrock_server.server_name
    assert snapshot.result["outcome"] == "started"
    assert await real_bedrock_server.is_running()
    assert app_context.task_manager._plugin_owners[task_id] == "autostart"
    assert await app_context.task_manager.get_task(task_id, username="other") is None


async def test_unscoped_api_access_raises_attribute_error(app_context, plugin_factory):
    plugin = await plugin_factory(
        "legacy_caller",
        "from bedrock_server_manager import PluginBase\nclass Probe(PluginBase):\n    version = '1.0'\n",
    )
    api = plugin.api
    for name in (
        "set_custom_global_setting",
        "get_plugin_data_path",
        "listen_for_event",
        "send_event",
    ):
        with pytest.raises(AttributeError):
            getattr(api, name)


async def test_plugin_path_permissions_and_blacklist(app_context, plugin_factory):
    granted_plugin = await plugin_factory(
        "granted_plugin",
        """
from bedrock_server_manager import PluginBase

class GrantedPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["path:servers", "settings:read"]
""",
    )
    res = await granted_plugin.api.settings.get_global_setting(
        GetGlobalSettingRequest(key="paths.servers")
    )
    assert res.status == "success"
    assert res.value == app_context.settings.get("paths.servers")

    servers_path = await granted_plugin.api.runtime.get_system_path("servers")
    assert str(servers_path) == str(
        Path(app_context.settings.get("paths.servers")).resolve()
    )

    with pytest.raises(PermissionError):
        await granted_plugin.api.settings.get_global_setting(
            GetGlobalSettingRequest(key="paths.backups")
        )
    with pytest.raises(PermissionError):
        await granted_plugin.api.runtime.get_system_path("backups")

    with pytest.raises(PermissionError):
        await granted_plugin.api.settings.get_global_setting(
            GetGlobalSettingRequest(key="paths.plugins")
        )
    with pytest.raises(PermissionError):
        await granted_plugin.api.settings.get_global_setting(
            GetGlobalSettingRequest(key="paths")
        )

    all_settings = await granted_plugin.api.settings.get_all_global_settings({})
    assert "paths" in all_settings.settings
    assert "servers" in all_settings.settings["paths"]
    assert "plugins" not in all_settings.settings["paths"]
    assert "backups" not in all_settings.settings["paths"]

    denied_plugin = await plugin_factory(
        "denied_plugin",
        """
from bedrock_server_manager import PluginBase

class DeniedPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["settings:read"]
""",
    )
    with pytest.raises(PermissionError):
        await denied_plugin.api.settings.get_global_setting(
            GetGlobalSettingRequest(key="paths.servers")
        )
    with pytest.raises(PermissionError):
        await denied_plugin.api.runtime.get_system_path("servers")
    all_denied = await denied_plugin.api.settings.get_all_global_settings({})
    assert "paths" not in all_denied.settings

    from bedrock_server_manager.error import UserInputError

    with pytest.raises(UserInputError, match="Invalid plugin file scope"):
        await granted_plugin.api.runtime.get_plugin_data_path(scope="shared")


async def test_unexposed_api_methods_raise_attribute_error_for_plugins(
    app_context, plugin_factory
):
    plugin = await plugin_factory(
        "probe_plugin",
        """
from bedrock_server_manager import PluginBase

class ProbePlugin(PluginBase):
    version = "1.0.0"
""",
    )
    with pytest.raises(AttributeError, match="is not exposed to plugins"):
        _ = plugin.api.settings.set_global_setting

    with pytest.raises(AttributeError, match="is not exposed to plugins"):
        _ = plugin.api.backup_restore.delete_server_backup

    with pytest.raises(AttributeError, match="is not exposed to plugins"):
        _ = plugin.api.server.delete_server_data

    with pytest.raises(AttributeError, match="is not exposed to plugins"):
        _ = plugin.api.plugins.reload_plugins


async def test_granular_capability_scopes(app_context, plugin_factory):
    from bedrock_server_manager.models import (
        AddPlayersManuallyRequest,
        AddServerBanRequest,
        AddToAllowlistRequest,
        CreateSnapshotRequest,
        EnableAddonRequest,
        ExportWorldRequest,
        GetAllKnownPlayersRequest,
        GetAllowlistRequest,
        GetAllServersDataRequest,
        GetApplicationDiagnosticsRequest,
        GetApplicationHealthRequest,
        GetApplicationMetricsRequest,
        GetPermissionsRequest,
        GetPluginStatusesRequest,
        GetPropertiesRequest,
        GetServerBansRequest,
        GetServerSettingRequest,
        GetWorldNameRequest,
        ListAvailableAddonsRequest,
        ListInstalledAddonsRequest,
        ListSchedulesRequest,
        ListSnapshotsRequest,
        ManageSnapshotRequest,
        PlanSnapshotRestoreRequest,
        ResetWorldRequest,
        RestoreSnapshotRequest,
        SetPermissionsRequest,
        SetPropertiesRequest,
        SetServerCustomValueRequest,
        UpdateServerRequest,
        WaitForServerLogRequest,
    )

    unscoped_plugin = await plugin_factory(
        "unscoped_test_plugin",
        """
from bedrock_server_manager import PluginBase

class UnscopedPlugin(PluginBase):
    version = "1.0.0"
    permissions = []
""",
    )

    cases = [
        (
            "application",
            "get_all_servers_data",
            GetAllServersDataRequest(),
            "servers:read",
        ),
        (
            "server",
            "get_setting",
            GetServerSettingRequest(server_name="test", key="settings.autostart"),
            "servers:read",
        ),
        (
            "server",
            "set_custom_value",
            SetServerCustomValueRequest(server_name="test", key="k", value="v"),
            "servers:configure",
        ),
        (
            "server",
            "wait_for_log",
            WaitForServerLogRequest(server_name="test", text="Ready"),
            "servers:logs",
        ),
        (
            "settings",
            "get_global_setting",
            GetGlobalSettingRequest(key="web.port"),
            "settings:read",
        ),
        ("settings", "get_all_global_settings", {}, "settings:read"),
        (
            "settings",
            "set_custom_global_setting",
            SetCustomGlobalSettingRequest(key="k", value="v"),
            "settings:manage",
        ),
        (
            "system",
            "get_application_health",
            GetApplicationHealthRequest(),
            "health:read",
        ),
        (
            "system",
            "get_application_metrics",
            GetApplicationMetricsRequest(),
            "runtime:metrics",
        ),
        (
            "install",
            "update_server",
            UpdateServerRequest(server_name="test"),
            "servers:install",
        ),
        (
            "properties",
            "get_properties",
            GetPropertiesRequest(server_name="test"),
            "properties:read",
        ),
        (
            "properties",
            "set_properties",
            SetPropertiesRequest(server_name="test", properties_to_update={}),
            "properties:manage",
        ),
        (
            "permissions",
            "get_permissions",
            GetPermissionsRequest(server_name="test"),
            "permissions:read",
        ),
        (
            "permissions",
            "set_permissions",
            SetPermissionsRequest.model_validate(
                {
                    "server_name": "test",
                    "players": [
                        {"xuid": "123", "name": "player", "permission": "operator"}
                    ],
                }
            ),
            "permissions:manage",
        ),
        (
            "allowlist",
            "get_allowlist",
            GetAllowlistRequest(server_name="test"),
            "allowlist:read",
        ),
        (
            "allowlist",
            "add_to_allowlist",
            AddToAllowlistRequest.model_validate(
                {"server_name": "test", "players": [{"name": "Steve"}]}
            ),
            "allowlist:manage",
        ),
        (
            "ban",
            "get_server_bans",
            GetServerBansRequest(server_name="test"),
            "bans:read",
        ),
        (
            "ban",
            "add_server_ban",
            AddServerBanRequest.model_validate(
                {"server_name": "test", "players": [{"xuid": "123", "name": "p"}]}
            ),
            "bans:manage",
        ),
        (
            "player",
            "get_all_known_players",
            GetAllKnownPlayersRequest(),
            "players:read",
        ),
        (
            "player",
            "add_players_manually",
            AddPlayersManuallyRequest.model_validate(
                {"players": [{"name": "player", "xuid": "123"}]}
            ),
            "players:manage",
        ),
        (
            "world",
            "get_world_name",
            GetWorldNameRequest(server_name="test"),
            "worlds:read",
        ),
        (
            "world",
            "export_world",
            ExportWorldRequest(server_name="test"),
            "worlds:manage",
        ),
        (
            "world",
            "reset_world",
            ResetWorldRequest(server_name="test"),
            "worlds:reset",
        ),
        (
            "addon",
            "list_available_addons",
            ListAvailableAddonsRequest(),
            "content:read",
        ),
        (
            "addon",
            "list_installed_addons",
            ListInstalledAddonsRequest(server_name="test"),
            "addons:read",
        ),
        (
            "addon",
            "enable_addon",
            EnableAddonRequest(
                server_name="test",
                addons=[{"pack_uuid": "uuid", "pack_type": "behavior"}],
            ),
            "addons:manage",
        ),
        (
            "backup_restore",
            "list_server_snapshots",
            ListSnapshotsRequest(server_name="test"),
            "backups:read",
        ),
        (
            "backup_restore",
            "create_server_backup",
            CreateSnapshotRequest(server_name="test"),
            "backups:create",
        ),
        (
            "backup_restore",
            "plan_server_restore",
            PlanSnapshotRestoreRequest(
                server_name="test", backup_id="snap1", components=["world"]
            ),
            "backups:restore",
        ),
        (
            "backup_restore",
            "restore_server_snapshot",
            RestoreSnapshotRequest(
                server_name="test",
                backup_id="snap1",
                components=["world"],
                token="tok",
            ),
            "backups:restore",
        ),
        (
            "backup_restore",
            "manage_server_snapshot",
            ManageSnapshotRequest(server_name="test", backup_id="snap1", action="pin"),
            "backups:manage",
        ),
        (
            "plugins",
            "get_plugin_statuses",
            GetPluginStatusesRequest(),
            "plugins:read",
        ),
        ("scheduler", "list_schedules", ListSchedulesRequest(), "scheduler:read"),
        (
            "diagnostics",
            "get_application_diagnostics",
            GetApplicationDiagnosticsRequest(),
            "diagnostics:read",
        ),
    ]

    for namespace, method_name, request, expected_scope in cases:
        method = getattr(getattr(unscoped_plugin.api, namespace), method_name)
        with pytest.raises(PermissionError, match=expected_scope):
            await method(request)


async def test_plugin_credentials_scope_isolation_and_lifecycle(
    app_context, plugin_factory
):
    from bedrock_server_manager import PluginFileStat
    from bedrock_server_manager.error import UserInputError

    plugin_a = await plugin_factory(
        "cred_alpha",
        "from bedrock_server_manager import PluginBase\nclass Alpha(PluginBase):\n    version = '1.0'\n",
    )
    plugin_b = await plugin_factory(
        "cred_beta",
        "from bedrock_server_manager import PluginBase\nclass Beta(PluginBase):\n    version = '1.0'\n",
    )

    # Write, read, list, exists, stat, and delete via bound runtime helpers
    await plugin_a.api.runtime.write_plugin_file(
        "webhook.key", "alpha-secret-token", scope="credentials", format="key"
    )
    await plugin_a.api.runtime.write_plugin_file(
        "oauth/tokens.json", {"token": "xyz"}, scope="credentials", format="json"
    )

    assert (
        await plugin_a.api.runtime.read_plugin_file(
            "webhook.key", scope="credentials", format="key"
        )
        == "alpha-secret-token"
    )
    assert await plugin_a.api.runtime.list_plugin_files(scope="credentials") == [
        "oauth/tokens.json",
        "webhook.key",
    ]
    assert (
        await plugin_a.api.runtime.plugin_file_exists(
            "webhook.key", scope="credentials"
        )
        is True
    )
    meta = await plugin_a.api.runtime.stat_plugin_file(
        "webhook.key", scope="credentials"
    )
    assert isinstance(meta, PluginFileStat)
    assert meta.path == "webhook.key"
    assert meta.scope == "credentials"
    assert meta.size == len(b"alpha-secret-token\n")

    # Plugin B cannot see or touch Plugin A's credentials
    assert await plugin_b.api.runtime.list_plugin_files(scope="credentials") == []
    assert (
        await plugin_b.api.runtime.plugin_file_exists(
            "webhook.key", scope="credentials"
        )
        is False
    )
    with pytest.raises(FileNotFoundError):
        await plugin_b.api.runtime.read_plugin_file(
            "webhook.key", scope="credentials", format="key"
        )

    # Caller cannot spoof plugin_name or app_context
    with pytest.raises(TypeError, match="injected"):
        await plugin_b.api.runtime.read_plugin_file(
            "webhook.key", scope="credentials", plugin_name="cred_alpha"
        )
    with pytest.raises(TypeError, match="injected"):
        await plugin_b.api.runtime.list_plugin_files(
            scope="credentials", plugin_name="cred_alpha"
        )

    # Raw credentials path is intentionally disallowed via get_plugin_data_path
    with pytest.raises(UserInputError, match="get_plugin_data_path"):
        await plugin_a.api.runtime.get_plugin_data_path(scope="credentials")

    # Diagnostics and settings never include credential secrets
    diag_report = await app_context.diagnostics.report()
    assert "alpha-secret-token" not in diag_report.model_dump_json()
    assert "alpha-secret-token" not in str(app_context.state.settings.to_dict())

    # Delete file works and removes only own file
    assert (
        await plugin_a.api.runtime.delete_plugin_file(
            "webhook.key", scope="credentials"
        )
        is True
    )
    assert (
        await plugin_a.api.runtime.plugin_file_exists(
            "webhook.key", scope="credentials"
        )
        is False
    )

    # Unloaded plugin generation cannot invoke credential runtime helpers
    stale_api = plugin_a.api
    await app_context.plugin_manager.unload_plugin_by_name("cred_alpha")
    with pytest.raises(RuntimeError):
        await stale_api.runtime.list_plugin_files(scope="credentials")
