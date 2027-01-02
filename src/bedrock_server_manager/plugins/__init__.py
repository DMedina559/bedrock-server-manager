"""Public plugin exports load lazily so importing plugins.sdk does not load plugins.host."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..credentials.generators import GeneratedSecret as GeneratedSecret
    from ..credentials.generators import generated_secret as generated_secret
    from ..events import CancellableEvent as CancellableEvent
    from .bridge.api_bridge import AppAPI as AppAPI
    from .bridge.api_bridge import api_method as api_method
    from .host.files import PluginFileStat as PluginFileStat
    from .host.plugin_manager import PluginManager as PluginManager
    from .sdk.app_event import app_event as app_event
    from .sdk.decorators import data_provider as data_provider
    from .sdk.decorators import diagnostic_provider as diagnostic_provider
    from .sdk.decorators import player_profile_provider as player_profile_provider
    from .sdk.decorators import scheduled_task as scheduled_task
    from .sdk.decorators import target_adapter as target_adapter
    from .sdk.plugin_base import PluginBase as PluginBase
    from .sdk.plugin_base import PluginContext as PluginContext
    from .sdk.scopes import PluginScope as PluginScope
    from .sdk.task_loop import task_loop as task_loop
    from .sdk.version import PLUGIN_API_VERSION as PLUGIN_API_VERSION
    from .sdk.version import PLUGIN_EXT_API_PREFIX as PLUGIN_EXT_API_PREFIX
    from .sdk.version import PluginApiCompatibility as PluginApiCompatibility

_EXPORTS: dict[str, tuple[str, str]] = {
    "GeneratedSecret": ("..credentials.generators", "GeneratedSecret"),
    "generated_secret": ("..credentials.generators", "generated_secret"),
    "CancellableEvent": ("..events", "CancellableEvent"),
    "AppAPI": (".bridge.api_bridge", "AppAPI"),
    "api_method": (".bridge.api_bridge", "api_method"),
    "PluginFileStat": (".host.files", "PluginFileStat"),
    "PluginManager": (".host.plugin_manager", "PluginManager"),
    "app_event": (".sdk.app_event", "app_event"),
    "data_provider": (".sdk.decorators", "data_provider"),
    "diagnostic_provider": (".sdk.decorators", "diagnostic_provider"),
    "player_profile_provider": (".sdk.decorators", "player_profile_provider"),
    "scheduled_task": (".sdk.decorators", "scheduled_task"),
    "target_adapter": (".sdk.decorators", "target_adapter"),
    "PluginBase": (".sdk.plugin_base", "PluginBase"),
    "PluginContext": (".sdk.plugin_base", "PluginContext"),
    "PluginScope": (".sdk.scopes", "PluginScope"),
    "task_loop": (".sdk.task_loop", "task_loop"),
    "PLUGIN_API_VERSION": (".sdk.version", "PLUGIN_API_VERSION"),
    "PLUGIN_EXT_API_PREFIX": (".sdk.version", "PLUGIN_EXT_API_PREFIX"),
    "PluginApiCompatibility": (".sdk.version", "PluginApiCompatibility"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "PLUGIN_API_VERSION",
    "PLUGIN_EXT_API_PREFIX",
    "PluginApiCompatibility",
    "PluginBase",
    "PluginContext",
    "PluginFileStat",
    "PluginManager",
    "PluginScope",
    "AppAPI",
    "api_method",
    "app_event",
    "scheduled_task",
    "target_adapter",
    "diagnostic_provider",
    "data_provider",
    "player_profile_provider",
    "CancellableEvent",
    "GeneratedSecret",
    "generated_secret",
    "task_loop",
]
