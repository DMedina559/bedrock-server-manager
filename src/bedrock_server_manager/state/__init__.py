"""Application state exports load lazily so state.primitives stays isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..foundation.revision import RevisionClock as RevisionClock
    from ..foundation.revision import StateRevision as StateRevision
    from ..foundation.revision import revision_clock as revision_clock
    from .app_state import AppState as AppState
    from .models import EntityStateMap as EntityStateMap
    from .models import PluginInfoState as PluginInfoState
    from .models import PluginState as PluginState
    from .models import RuntimeState as RuntimeState
    from .models import SchedulerState as SchedulerState
    from .models import ServerConfigState as ServerConfigState
    from .models import ServerRuntimeInfo as ServerRuntimeInfo
    from .models import ServerState as ServerState
    from .models import UserInfoState as UserInfoState
    from .models import UserRole as UserRole
    from .models import UserState as UserState
    from .models import json_equal as json_equal
    from .settings import GeneralSettings as GeneralSettings
    from .settings import MonitoringSettings as MonitoringSettings
    from .settings import PathsSettings as PathsSettings
    from .settings import RetentionSettings as RetentionSettings
    from .settings import SettingsState as SettingsState
    from .settings import WebSettings as WebSettings

_EXPORTS: dict[str, tuple[str, str]] = {
    "AppState": (".app_state", "AppState"),
    "EntityStateMap": (".primitives", "EntityStateMap"),
    "json_equal": (".primitives", "json_equal"),
    "PluginInfoState": (".models", "PluginInfoState"),
    "PluginState": (".models", "PluginState"),
    "RuntimeState": (".models", "RuntimeState"),
    "SchedulerState": (".models", "SchedulerState"),
    "ServerConfigState": (".models", "ServerConfigState"),
    "ServerRuntimeInfo": (".models", "ServerRuntimeInfo"),
    "ServerState": (".models", "ServerState"),
    "UserInfoState": (".models", "UserInfoState"),
    "UserRole": (".models", "UserRole"),
    "UserState": (".models", "UserState"),
    "RevisionClock": (".revision", "RevisionClock"),
    "StateRevision": (".revision", "StateRevision"),
    "revision_clock": (".revision", "revision_clock"),
    "GeneralSettings": (".settings", "GeneralSettings"),
    "MonitoringSettings": (".settings", "MonitoringSettings"),
    "PathsSettings": (".settings", "PathsSettings"),
    "RetentionSettings": (".settings", "RetentionSettings"),
    "SettingsState": (".settings", "SettingsState"),
    "WebSettings": (".settings", "WebSettings"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "AppState",
    "EntityStateMap",
    "json_equal",
    "PluginInfoState",
    "PluginState",
    "RuntimeState",
    "SchedulerState",
    "ServerConfigState",
    "ServerRuntimeInfo",
    "ServerState",
    "UserInfoState",
    "UserRole",
    "UserState",
    "RevisionClock",
    "StateRevision",
    "revision_clock",
    "GeneralSettings",
    "MonitoringSettings",
    "PathsSettings",
    "RetentionSettings",
    "SettingsState",
    "WebSettings",
]
