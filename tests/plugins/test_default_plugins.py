"""Unit tests for built-in default plugins."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.models import (
    AddToAllowlistResponse,
    RemoveFromAllowlistResponse,
    SendCommandRequest,
    SetPermissionsResponse,
    StartServerRequest,
)
from bedrock_server_manager.plugins.default.auto_reload_config import AutoReloadPlugin
from bedrock_server_manager.plugins.default.autostart_plugin import AutostartServers
from bedrock_server_manager.plugins.default.server_lifecycle_notifications import (
    ServerLifecycleNotificationsPlugin,
)
from bedrock_server_manager.plugins.default.world_operation_notifications import (
    WorldOperationNotificationsPlugin,
)


def _make_api(**overrides):
    api = SimpleNamespace(
        application=SimpleNamespace(get_all_servers_data=AsyncMock()),
        server=SimpleNamespace(
            get_setting=AsyncMock(),
            start=AsyncMock(),
            send_command=AsyncMock(),
            get_summary=AsyncMock(),
        ),
        runtime=SimpleNamespace(run_task=AsyncMock()),
        plugins=SimpleNamespace(
            get_plugin_setting=AsyncMock(
                return_value=SimpleNamespace(status="success", value=True)
            )
        ),
    )
    for key, val in overrides.items():
        setattr(api, key, val)
    return api


async def test_autostart_starts_enabled_servers_and_isolates_failures():
    api = _make_api()
    api.application.get_all_servers_data.return_value = SimpleNamespace(
        servers=[
            SimpleNamespace(name="srv_on"),
            SimpleNamespace(name="srv_off"),
            SimpleNamespace(name="srv_err"),
            SimpleNamespace(name="srv_on_2"),
            SimpleNamespace(name=""),
        ]
    )

    async def get_setting(request):
        if request.server_name == "srv_err":
            raise RuntimeError("boom")
        return SimpleNamespace(value=request.server_name in {"srv_on", "srv_on_2"})

    api.server.get_setting.side_effect = get_setting
    plugin = AutostartServers("autostart_plugin", api, logging.getLogger("test"))

    await plugin.autostart_servers()

    assert api.runtime.run_task.await_count == 2
    started = [
        call.kwargs["request"].server_name
        for call in api.runtime.run_task.await_args_list
    ]
    assert started == ["srv_on", "srv_on_2"]
    assert isinstance(
        api.runtime.run_task.await_args_list[0].kwargs["request"], StartServerRequest
    )


async def test_auto_reload_allowlist_and_permissions(monkeypatch):
    api = _make_api()
    plugin = AutoReloadPlugin("auto_reload_config", api, logging.getLogger("test"))
    monkeypatch.setattr(plugin, "_is_server_running", AsyncMock(return_value=True))

    # Added players -> reload sent
    await plugin.send_allowlist_reload_command(
        server_name="survival",
        result=AddToAllowlistResponse(
            server_name="survival",
            status="success",
            message="ok",
            applied=["Steve", "Alex"],
        ),
    )
    assert api.server.send_command.await_count == 1
    req = api.server.send_command.await_args.kwargs["request"]
    assert isinstance(req, SendCommandRequest)
    assert req.server_name == "survival"
    assert req.command == "allowlist reload"

    # Zero added (all skipped) -> skipped
    api.server.send_command.reset_mock()
    await plugin.send_allowlist_reload_command(
        server_name="survival",
        result=AddToAllowlistResponse(
            server_name="survival",
            status="skipped",
            message="ok",
            skipped=["Steve"],
        ),
    )
    api.server.send_command.assert_not_awaited()

    # Removed players -> reload sent
    await plugin.send_allowlist_reload_command(
        server_name="survival",
        result=RemoveFromAllowlistResponse(
            server_name="survival",
            status="success",
            message="ok",
            applied=["Alex"],
        ),
    )
    assert api.server.send_command.await_count == 1

    # Permission change -> reload sent
    api.server.send_command.reset_mock()
    await plugin.send_permission_reload_command(
        server_name="survival",
        result=SetPermissionsResponse(
            server_name="survival",
            status="success",
            message="ok",
            applied=["123"],
        ),
    )
    assert api.server.send_command.await_count == 1
    assert (
        api.server.send_command.await_args.kwargs["request"].command
        == "permission reload"
    )

    # Server stopped -> skipped
    api.server.send_command.reset_mock()
    monkeypatch.setattr(plugin, "_is_server_running", AsyncMock(return_value=False))
    await plugin.send_permission_reload_command(
        server_name="survival",
        result=SetPermissionsResponse(
            server_name="survival",
            status="success",
            message="ok",
            applied=["123"],
        ),
    )
    api.server.send_command.assert_not_awaited()


async def test_auto_reload_swallows_command_error(monkeypatch):
    api = _make_api()
    api.server.send_command.side_effect = RuntimeError("pipe closed")
    plugin = AutoReloadPlugin("auto_reload_config", api, logging.getLogger("test"))
    monkeypatch.setattr(plugin, "_is_server_running", AsyncMock(return_value=True))

    await plugin.send_permission_reload_command(
        server_name="survival",
        result=SetPermissionsResponse(
            server_name="survival",
            status="success",
            message="ok",
            applied=["123"],
        ),
    )
    assert api.server.send_command.await_count == 1


@pytest.mark.parametrize(
    ("plugin_cls", "handler_name"),
    [
        (ServerLifecycleNotificationsPlugin, "send_shutdown_warning"),
        (WorldOperationNotificationsPlugin, "send_import_warning"),
    ],
)
async def test_notification_plugins_guard_missing_server_and_summary_errors(
    plugin_cls, handler_name
):
    api = _make_api()
    api.server.get_summary.side_effect = RuntimeError("summary unavailable")
    plugin = plugin_cls("notif_test", api, logging.getLogger("test"))

    assert await plugin._safe_player_count("survival") == 0
    await getattr(plugin, handler_name)()
    api.server.send_command.assert_not_awaited()
