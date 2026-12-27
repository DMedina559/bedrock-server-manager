"""Services exports load lazily so services.lifecycle and tasks stay isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .auth.user_service import UserService as UserService
    from .metrics_service import MetricsService as MetricsService
    from .metrics_service import ResourceMonitor as ResourceMonitor
    from .plugin_service import PluginService as PluginService
    from .server_service import ServerService as ServerService
    from .settings_service import SettingsService as SettingsService
    from .tasks.task_service import TaskManager as TaskManager
    from .tasks.task_service import TaskRecord as TaskRecord

_EXPORTS: dict[str, tuple[str, str]] = {
    "MetricsService": (".metrics_service", "MetricsService"),
    "PluginService": (".plugin_service", "PluginService"),
    "ResourceMonitor": (".metrics_service", "ResourceMonitor"),
    "ServerService": (".server_service", "ServerService"),
    "SettingsService": (".settings_service", "SettingsService"),
    "TaskManager": (".tasks.task_service", "TaskManager"),
    "TaskRecord": (".tasks.task_service", "TaskRecord"),
    "UserService": (".auth.user_service", "UserService"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "MetricsService",
    "PluginService",
    "ResourceMonitor",
    "ServerService",
    "SettingsService",
    "TaskManager",
    "TaskRecord",
    "UserService",
]
