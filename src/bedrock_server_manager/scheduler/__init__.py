"""Scheduler exports load lazily so scheduler.engine stays isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .coordinator import ExecutionGroupCoordinator as ExecutionGroupCoordinator
    from .engine import occurrences as occurrences
    from .engine import signature as signature
    from .engine import status as status
    from .planner import ExecutionPlan as ExecutionPlan
    from .planner import ExecutionPlanner as ExecutionPlanner
    from .planner import PlannedTarget as PlannedTarget
    from .runner import DeferredRun as DeferredRun
    from .runner import activation as activation
    from .runner import candidate as candidate
    from .runner import next_attempt as next_attempt
    from .runner import run_schedule as run_schedule
    from .service import Scheduler as Scheduler
    from .targets import BackupDestinationTargetModel as BackupDestinationTargetModel
    from .targets import MarketplaceSourceTargetModel as MarketplaceSourceTargetModel
    from .targets import PlayerTargetModel as PlayerTargetModel
    from .targets import ServerPlayerTargetModel as ServerPlayerTargetModel
    from .targets import ServerTargetModel as ServerTargetModel
    from .targets import TargetAdapter as TargetAdapter
    from .targets import TargetAdapterRegistry as TargetAdapterRegistry
    from .targets import TargetModel as TargetModel
    from .targets import TargetOption as TargetOption
    from .targets import resource_ids_field as resource_ids_field
    from .tasks import TaskDefinition as TaskDefinition
    from .tasks import TaskRegistry as TaskRegistry

_EXPORTS: dict[str, tuple[str, str]] = {
    "ExecutionGroupCoordinator": (".coordinator", "ExecutionGroupCoordinator"),
    "occurrences": (".engine", "occurrences"),
    "signature": (".engine", "signature"),
    "status": (".engine", "status"),
    "ExecutionPlan": (".planner", "ExecutionPlan"),
    "ExecutionPlanner": (".planner", "ExecutionPlanner"),
    "PlannedTarget": (".planner", "PlannedTarget"),
    "DeferredRun": (".runner", "DeferredRun"),
    "activation": (".runner", "activation"),
    "candidate": (".runner", "candidate"),
    "next_attempt": (".runner", "next_attempt"),
    "run_schedule": (".runner", "run_schedule"),
    "Scheduler": (".service", "Scheduler"),
    "BackupDestinationTargetModel": (".targets", "BackupDestinationTargetModel"),
    "MarketplaceSourceTargetModel": (".targets", "MarketplaceSourceTargetModel"),
    "PlayerTargetModel": (".targets", "PlayerTargetModel"),
    "ServerPlayerTargetModel": (".targets", "ServerPlayerTargetModel"),
    "ServerTargetModel": (".targets", "ServerTargetModel"),
    "TargetAdapter": (".targets", "TargetAdapter"),
    "TargetAdapterRegistry": (".targets", "TargetAdapterRegistry"),
    "TargetModel": (".targets", "TargetModel"),
    "TargetOption": (".targets", "TargetOption"),
    "resource_ids_field": (".targets", "resource_ids_field"),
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
    "ExecutionGroupCoordinator",
    "occurrences",
    "signature",
    "status",
    "ExecutionPlan",
    "ExecutionPlanner",
    "PlannedTarget",
    "DeferredRun",
    "activation",
    "candidate",
    "next_attempt",
    "run_schedule",
    "Scheduler",
    "BackupDestinationTargetModel",
    "MarketplaceSourceTargetModel",
    "PlayerTargetModel",
    "ServerPlayerTargetModel",
    "ServerTargetModel",
    "TargetAdapter",
    "TargetAdapterRegistry",
    "TargetModel",
    "TargetOption",
    "resource_ids_field",
    "TaskDefinition",
    "TaskRegistry",
]
