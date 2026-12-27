"""Scheduler exports load lazily so scheduler.engine stays isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import occurrences as occurrences
    from .engine import signature as signature
    from .engine import status as status
    from .runner import DeferredRun as DeferredRun
    from .runner import activation as activation
    from .runner import candidate as candidate
    from .runner import next_attempt as next_attempt
    from .runner import run_schedule as run_schedule
    from .service import Scheduler as Scheduler
    from .tasks import TaskDefinition as TaskDefinition
    from .tasks import TaskRegistry as TaskRegistry

_EXPORTS: dict[str, tuple[str, str]] = {
    "occurrences": (".engine", "occurrences"),
    "signature": (".engine", "signature"),
    "status": (".engine", "status"),
    "DeferredRun": (".runner", "DeferredRun"),
    "activation": (".runner", "activation"),
    "candidate": (".runner", "candidate"),
    "next_attempt": (".runner", "next_attempt"),
    "run_schedule": (".runner", "run_schedule"),
    "Scheduler": (".service", "Scheduler"),
    "TaskDefinition": (".tasks", "TaskDefinition"),
    "TaskRegistry": (".tasks", "TaskRegistry"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "occurrences",
    "signature",
    "status",
    "DeferredRun",
    "activation",
    "candidate",
    "next_attempt",
    "run_schedule",
    "Scheduler",
    "TaskDefinition",
    "TaskRegistry",
]
