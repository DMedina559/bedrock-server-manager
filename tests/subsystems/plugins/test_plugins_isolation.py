"""Standalone isolation tests for plugin runtime primitives and scope checks."""

from __future__ import annotations

from typing import Any

import pytest

from bedrock_server_manager.plugins.sdk.event_api import PluginEventAPI
from bedrock_server_manager.plugins.sdk.operation_api import PluginOperationAPI
from bedrock_server_manager.plugins.sdk.scopes import (
    PluginScope,
    require_plugin_permission,
)


class _FakePluginManager:
    def __init__(self, granted: dict[str, frozenset[str]]) -> None:
        self._granted = granted

    def get_granted_permissions(self, plugin_name: str) -> frozenset[str]:
        return self._granted.get(plugin_name, frozenset())


class _FakeHost:
    def __init__(self, granted: dict[str, frozenset[str]]) -> None:
        self._pm = _FakePluginManager(granted)

    @property
    def plugin_manager(self) -> Any:
        return self._pm


def test_require_plugin_permission_uses_minimal_host_protocol() -> None:
    host = _FakeHost({"demo": frozenset({PluginScope.SERVERS_READ})})
    require_plugin_permission(host, "demo", PluginScope.SERVERS_READ)
    with pytest.raises(PermissionError):
        require_plugin_permission(host, "demo", PluginScope.BACKUPS_CREATE)


async def test_plugin_event_and_operation_apis_run_without_app_context() -> None:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _dispatch(action: str, *args: Any, **kwargs: Any) -> Any:
        calls.append((action, args, kwargs))
        return None

    events = PluginEventAPI(_dispatch)
    ops = PluginOperationAPI(_dispatch)

    assert events.current() is None
    assert ops.current() is None
    assert len(calls) == 2


def test_importing_plugin_sdk_does_not_load_host_bridge_api_or_web() -> None:
    import subprocess
    import sys

    script = """
import sys
import bedrock_server_manager.plugins.sdk.decorators
import bedrock_server_manager.plugins.sdk.settings
for forbidden in (
    "bedrock_server_manager.plugins.host",
    "bedrock_server_manager.plugins.host.plugin_manager",
    "bedrock_server_manager.plugins.bridge.api_bridge",
    "bedrock_server_manager.api",
    "bedrock_server_manager.web",
):
    assert forbidden not in sys.modules, f"unexpectedly loaded: {forbidden}"
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
