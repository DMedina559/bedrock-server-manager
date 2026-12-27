"""Application event subsystem; usable without plugins or a web server."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .builtin.player import PlayerSnapshot
    from .builtin.server import StatusRequest, StatusResult
    from .bus import EventBus, EventDispatchRejected
    from .context import EventNotification, EventPayload, PluginEvent
    from .control import CancellableEvent
    from .decorator import trigger_event
    from .models import (
        EventActivityQuery,
        EventDefinition,
        EventDiagnostics,
        EventEnvelope,
        EventFilter,
        EventOptions,
        EventSubscriptionInfo,
        EventSubscriptions,
    )
    from .operations import (
        OperationActivity,
        OperationActivityQuery,
        OperationName,
        OperationResultQuery,
        OperationSequence,
        OperationSnapshot,
    )
    from .publisher import EventPublisher
    from .registry import EventRegistry

_EXPORTS: dict[str, tuple[str, str]] = {
    "CancellableEvent": (".control", "CancellableEvent"),
    "EventActivityQuery": (".models", "EventActivityQuery"),
    "EventBus": (".bus", "EventBus"),
    "EventDefinition": (".models", "EventDefinition"),
    "EventDiagnostics": (".models", "EventDiagnostics"),
    "EventDispatchRejected": (".bus", "EventDispatchRejected"),
    "EventEnvelope": (".models", "EventEnvelope"),
    "EventFilter": (".models", "EventFilter"),
    "EventNotification": (".context", "EventNotification"),
    "EventOptions": (".models", "EventOptions"),
    "EventPayload": (".context", "EventPayload"),
    "EventPublisher": (".publisher", "EventPublisher"),
    "EventRegistry": (".registry", "EventRegistry"),
    "EventSubscriptionInfo": (".models", "EventSubscriptionInfo"),
    "EventSubscriptions": (".models", "EventSubscriptions"),
    "OperationActivity": (".operations", "OperationActivity"),
    "OperationActivityQuery": (".operations", "OperationActivityQuery"),
    "OperationName": (".operations", "OperationName"),
    "OperationResultQuery": (".operations", "OperationResultQuery"),
    "OperationSequence": (".operations", "OperationSequence"),
    "OperationSnapshot": (".operations", "OperationSnapshot"),
    "PlayerSnapshot": (".builtin.player", "PlayerSnapshot"),
    "PluginEvent": (".context", "PluginEvent"),
    "StatusRequest": (".builtin.server", "StatusRequest"),
    "StatusResult": (".builtin.server", "StatusResult"),
    "trigger_event": (".decorator", "trigger_event"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "CancellableEvent",
    "EventActivityQuery",
    "EventBus",
    "EventDefinition",
    "EventDiagnostics",
    "EventDispatchRejected",
    "EventEnvelope",
    "EventFilter",
    "EventNotification",
    "EventOptions",
    "EventPayload",
    "EventPublisher",
    "EventRegistry",
    "EventSubscriptionInfo",
    "EventSubscriptions",
    "OperationActivity",
    "OperationActivityQuery",
    "OperationName",
    "OperationResultQuery",
    "OperationSequence",
    "OperationSnapshot",
    "PlayerSnapshot",
    "PluginEvent",
    "StatusRequest",
    "StatusResult",
    "trigger_event",
]
