"""Public exports are lazy so core/event imports do not bootstrap APIs or HTTP."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from . import error as errors
from .config.const import get_installed_version

if TYPE_CHECKING:
    from . import api as api
    from . import models as models
    from .backups.kernel.contents import DEFAULT_COMPONENTS as DEFAULT_COMPONENTS
    from .backups.kernel.contents import BackupComponents as BackupComponents
    from .backups.kernel.contents import (
        BackupContentSelection as BackupContentSelection,
    )
    from .backups.kernel.contents import BackupMode as BackupMode
    from .backups.kernel.contents import SelectableComponent as SelectableComponent
    from .events import CancellableEvent as CancellableEvent
    from .events import EventActivityQuery as EventActivityQuery
    from .events import EventFilter as EventFilter
    from .events import EventNotification as EventNotification
    from .events import OperationActivity as OperationActivity
    from .events import OperationActivityQuery as OperationActivityQuery
    from .events import OperationName as OperationName
    from .events import OperationResultQuery as OperationResultQuery
    from .events import OperationSequence as OperationSequence
    from .events import OperationSnapshot as OperationSnapshot
    from .events import PluginEvent as PluginEvent
    from .models import TaskAcceptedResponse as TaskAcceptedResponse
    from .plugins import PLUGIN_API_VERSION as PLUGIN_API_VERSION
    from .plugins import PLUGIN_EXT_API_PREFIX as PLUGIN_EXT_API_PREFIX
    from .plugins import PluginBase as PluginBase
    from .plugins import PluginContext as PluginContext
    from .plugins.host.files import PluginFileStat as PluginFileStat
    from .plugins.sdk.app_event import app_event as app_event
    from .plugins.sdk.decorators import data_provider as data_provider
    from .plugins.sdk.decorators import diagnostic_provider as diagnostic_provider
    from .plugins.sdk.decorators import (
        player_profile_provider as player_profile_provider,
    )
    from .plugins.sdk.decorators import scheduled_task as scheduled_task
    from .plugins.sdk.decorators import target_adapter as target_adapter
    from .plugins.sdk.scopes import PluginScope as PluginScope
    from .plugins.sdk.settings import ExistingServerName as ExistingServerName
    from .plugins.sdk.task_loop import task_loop as task_loop
    from .scheduler.targets import (
        BackupDestinationTargetModel as BackupDestinationTargetModel,
    )
    from .scheduler.targets import (
        MarketplaceSourceTargetModel as MarketplaceSourceTargetModel,
    )
    from .scheduler.targets import PlayerTargetModel as PlayerTargetModel
    from .scheduler.targets import ServerPlayerTargetModel as ServerPlayerTargetModel
    from .scheduler.targets import ServerTargetModel as ServerTargetModel
    from .scheduler.targets import TargetModel as TargetModel
    from .scheduler.targets import TargetOption as TargetOption
    from .scheduler.targets import resource_ids_field as resource_ids_field
    from .web.deps.auth import get_current_user as get_current_user
    from .web.deps.auth import get_current_user_optional as get_current_user_optional
    from .web.deps.auth import require_permissions as require_permissions
    from .web.schemas import BaseApiResponse as BaseApiResponse
    from .web.schemas import UserResponse as UserResponse
    from .web.security.access_policy import Permission as Permission

__version__ = get_installed_version()
_EXPORTS = {
    "PLUGIN_API_VERSION": ("plugins", "PLUGIN_API_VERSION"),
    "PLUGIN_EXT_API_PREFIX": ("plugins", "PLUGIN_EXT_API_PREFIX"),
    "PluginBase": ("plugins", "PluginBase"),
    "PluginContext": ("plugins", "PluginContext"),
    "PluginFileStat": ("plugins.host.files", "PluginFileStat"),
    "PluginScope": ("plugins.sdk.scopes", "PluginScope"),
    "Permission": ("web.security.access_policy", "Permission"),
    "app_event": ("plugins", "app_event"),
    "scheduled_task": ("plugins", "scheduled_task"),
    "target_adapter": ("plugins", "target_adapter"),
    "TargetModel": ("scheduler.targets", "TargetModel"),
    "TargetOption": ("scheduler.targets", "TargetOption"),
    "ServerTargetModel": ("scheduler.targets", "ServerTargetModel"),
    "PlayerTargetModel": ("scheduler.targets", "PlayerTargetModel"),
    "ServerPlayerTargetModel": ("scheduler.targets", "ServerPlayerTargetModel"),
    "MarketplaceSourceTargetModel": (
        "scheduler.targets",
        "MarketplaceSourceTargetModel",
    ),
    "BackupDestinationTargetModel": (
        "scheduler.targets",
        "BackupDestinationTargetModel",
    ),
    "resource_ids_field": ("scheduler.targets", "resource_ids_field"),
    "diagnostic_provider": ("plugins", "diagnostic_provider"),
    "data_provider": ("plugins", "data_provider"),
    "player_profile_provider": ("plugins", "player_profile_provider"),
    "task_loop": ("plugins", "task_loop"),
    "ExistingServerName": ("plugins.sdk.settings", "ExistingServerName"),
    # Event & Operation types for plugins
    "CancellableEvent": ("events", "CancellableEvent"),
    "EventActivityQuery": ("events", "EventActivityQuery"),
    "EventFilter": ("events", "EventFilter"),
    "EventNotification": ("events", "EventNotification"),
    "PluginEvent": ("events", "PluginEvent"),
    "OperationActivity": ("events.operations", "OperationActivity"),
    "OperationActivityQuery": ("events.operations", "OperationActivityQuery"),
    "OperationName": ("events.operations", "OperationName"),
    "OperationResultQuery": ("events.operations", "OperationResultQuery"),
    "OperationSequence": ("events.operations", "OperationSequence"),
    "OperationSnapshot": ("events.operations", "OperationSnapshot"),
    # Backup content selection types for plugin settings
    "BackupComponents": ("backups.kernel.contents", "BackupComponents"),
    "BackupContentSelection": ("backups.kernel.contents", "BackupContentSelection"),
    "BackupMode": ("backups.kernel.contents", "BackupMode"),
    "DEFAULT_COMPONENTS": ("backups.kernel.contents", "DEFAULT_COMPONENTS"),
    "SelectableComponent": ("backups.kernel.contents", "SelectableComponent"),
    # Web auth dependencies & schemas for plugin FastAPI routers
    "get_current_user": ("web.deps.auth", "get_current_user"),
    "get_current_user_optional": ("web.deps.auth", "get_current_user_optional"),
    "require_permissions": ("web.deps.auth", "require_permissions"),
    "BaseApiResponse": ("web.schemas", "BaseApiResponse"),
    "TaskAcceptedResponse": ("models", "TaskAcceptedResponse"),
    "UserResponse": ("web.schemas", "UserResponse"),
}


def __getattr__(name: str) -> Any:
    if name in ("api", "models"):
        value = import_module(f".{name}", __name__)
    elif name in _EXPORTS:
        module, attribute = _EXPORTS[name]
        value = getattr(import_module("." + module, __name__), attribute)
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


__all__ = [
    "api",
    "models",
    "errors",
    "__version__",
    "PLUGIN_API_VERSION",
    "PLUGIN_EXT_API_PREFIX",
    "PluginBase",
    "PluginContext",
    "PluginFileStat",
    "PluginScope",
    "Permission",
    "app_event",
    "scheduled_task",
    "target_adapter",
    "TargetModel",
    "TargetOption",
    "ServerTargetModel",
    "PlayerTargetModel",
    "ServerPlayerTargetModel",
    "MarketplaceSourceTargetModel",
    "BackupDestinationTargetModel",
    "resource_ids_field",
    "diagnostic_provider",
    "data_provider",
    "player_profile_provider",
    "task_loop",
    "ExistingServerName",
    "CancellableEvent",
    "EventActivityQuery",
    "EventFilter",
    "EventNotification",
    "PluginEvent",
    "OperationActivity",
    "OperationActivityQuery",
    "OperationName",
    "OperationResultQuery",
    "OperationSequence",
    "OperationSnapshot",
    "BackupComponents",
    "BackupContentSelection",
    "BackupMode",
    "DEFAULT_COMPONENTS",
    "SelectableComponent",
    "get_current_user",
    "get_current_user_optional",
    "require_permissions",
    "BaseApiResponse",
    "TaskAcceptedResponse",
    "UserResponse",
]
