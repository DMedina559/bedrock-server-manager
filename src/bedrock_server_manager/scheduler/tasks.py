"""Unified task definition registry and options/target schemas for the scheduler."""

from __future__ import annotations

import inspect
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field

from ..backups.kernel.contents import BackupComponents, BackupMode
from .targets import ServerTargetModel, extract_target_resources

if TYPE_CHECKING:
    from ..context import AppContext

logger = logging.getLogger(__name__)

VALID_EXECUTION_MODES: tuple[str, ...] = ("parallel", "sequential", "staggered")
_UNSET: Any = object()


class BackupScheduleOptions(BaseModel):
    """Serializable options for scheduled server snapshot creation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    encrypted: bool | None = None
    mode: BackupMode | None = None
    components: BackupComponents | None = None
    stop_start_server: bool = False


class VerifyScheduleOptions(BaseModel):
    """Serializable options for scheduled backup archive verification."""

    model_config = ConfigDict(extra="forbid", strict=True)

    minimum_age_hours: int = Field(default=168, ge=0, le=8760)


class PruneDownloadsScheduleOptions(BaseModel):
    """Serializable options for scheduled download cache pruning."""

    model_config = ConfigDict(extra="forbid", strict=True)

    directory: str | None = Field(
        default=None,
        pattern=r"^(stable|preview)$",
        description="Optional download cache channel ('stable' or 'preview'); prunes both when omitted.",
    )
    keep_count: int | None = Field(
        default=None,
        ge=0,
        le=1000,
        description="Number of recent installer archives to retain per channel.",
    )


class SyncMarketplaceSourcesScheduleOptions(BaseModel):
    """Serializable options for scheduled BSM Marketplace source refreshes."""

    model_config = ConfigDict(extra="forbid", strict=True)

    force: bool = Field(
        default=False,
        description="Force-refresh all enabled BSM Marketplace sources even if cached catalogs are still fresh.",
    )


class EmptyScheduleOptions(BaseModel):
    """Options model for scheduled API tasks that take no extra options."""

    model_config = ConfigDict(extra="forbid", strict=True)


class PlayerReasonScheduleOptions(BaseModel):
    """Options model for scheduled player unban or kick tasks."""

    model_config = ConfigDict(extra="forbid", strict=True)

    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Optional administrative reason recorded in moderation history.",
    )


class PlayerBanScheduleOptions(BaseModel):
    """Options model for scheduled player ban tasks."""

    model_config = ConfigDict(extra="forbid", strict=True)

    reason: str | None = Field(
        default=None,
        max_length=255,
        description="Optional ban reason shown to the player.",
    )
    duration_seconds: int | None = Field(
        default=None,
        ge=60,
        le=315360000,
        description="Optional temporary ban duration in seconds.",
    )


class PlayerAllowlistAddScheduleOptions(BaseModel):
    """Options model for scheduled allowlist additions."""

    model_config = ConfigDict(extra="forbid", strict=True)

    ignores_player_limit: bool = Field(
        default=False,
        description="Allow the player to join even when the server is full.",
    )


class PlayerMessageScheduleOptions(BaseModel):
    """Options model for scheduled player messages."""

    model_config = ConfigDict(extra="forbid", strict=True)

    message: str = Field(
        min_length=1,
        max_length=500,
        description="Message text delivered to the targeted player.",
    )
    mode: str = Field(
        default="tell",
        pattern=r"^(tell|title|actionbar)$",
        description="Delivery mode: 'tell' (whisper), 'title', or 'actionbar'.",
    )


@dataclass(frozen=True)
class TaskDefinition:
    """Unified registration entry for built-in and plugin scheduled tasks."""

    name: str
    handler: Callable[..., Awaitable[Any]]
    owner: str = "application"
    generation: int = 0
    options_model: type[BaseModel] | None = None
    target_model: type[BaseModel] | None = None
    execution_modes: tuple[str, ...] = VALID_EXECUTION_MODES
    fan_out: bool = True
    timeout_seconds: float | None = 300
    requires_server_lock: bool = True
    with_context: bool = False
    manage_server_lock: bool = True
    exclude_unset_options: bool = False
    reconcile_handler: Callable[[Any, str], Awaitable[bool]] | None = None
    options_validator: (
        Callable[[Any, dict[str, Any] | None, dict[str, Any]], None] | None
    ) = None
    description: str = ""
    api_method_name: str | None = None

    def target_resources(self) -> dict[str, str]:
        """Return resource adapter mappings extracted from :attr:`target_model`."""
        return extract_target_resources(self.target_model)

    def to_metadata(self) -> dict[str, Any]:
        """Return JSON-serializable task metadata exposed to clients."""
        return {
            "options_schema": (
                self.options_model.model_json_schema()
                if self.options_model is not None
                else None
            ),
            "target_schema": (
                self.target_model.model_json_schema()
                if self.target_model is not None
                else None
            ),
            "target_resources": self.target_resources(),
            "execution_modes": list(self.execution_modes),
            "fan_out": self.fan_out,
            "timeout_seconds": self.timeout_seconds,
            "requires_server_lock": self.requires_server_lock,
            "with_context": self.with_context,
            "description": self.description,
            "owner": self.owner,
        }


def build_handler_kwargs(
    definition: TaskDefinition,
    *,
    target_payload: dict[str, Any] | None,
    raw_targets: dict[str, Any] | None,
    server_name: str | None,
    options: dict[str, Any],
    execution_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Adapt target, options, and context arguments to a task handler signature."""
    params: Mapping[str, inspect.Parameter]
    try:
        sig = inspect.signature(definition.handler)
        params = sig.parameters
    except (ValueError, TypeError):
        params = {}

    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}

    if "options" in params or has_varkw:
        kwargs["options"] = options

    if execution_context is not None and (
        definition.with_context or "execution_context" in params
    ):
        kwargs["execution_context"] = execution_context

    if definition.target_model is not None:
        if definition.fan_out:
            unit_value: Any = target_payload
            if (
                isinstance(target_payload, dict)
                and len(target_payload) == 1
                and "servers" in target_payload
                and isinstance(target_payload["servers"], str)
            ):
                unit_value = target_payload["servers"]
            if "target" in params or has_varkw:
                kwargs["target"] = unit_value
            if "server_name" in params and server_name is not None:
                kwargs["server_name"] = server_name
            elif (
                has_varkw
                and "target" not in params
                and server_name is not None
                and "server_name" not in kwargs
            ):
                kwargs["server_name"] = server_name
        else:
            batch_targets = (
                target_payload if target_payload is not None else raw_targets
            )
            if "targets" in params or has_varkw:
                kwargs["targets"] = batch_targets
            elif "target" in params:
                kwargs["target"] = batch_targets
    else:
        if "server_name" in params and params["server_name"].default is inspect._empty:
            kwargs["server_name"] = ""

    return kwargs


def _normalize_execution_modes(
    execution_modes: tuple[str, ...] | list[str] | None,
    *,
    target_model: type[BaseModel] | None,
    fan_out: bool,
) -> tuple[str, ...]:
    if execution_modes is None:
        if target_model is None or not fan_out:
            return ("parallel",)
        return VALID_EXECUTION_MODES
    normalized = tuple(dict.fromkeys(execution_modes))
    if not normalized:
        raise ValueError("Task execution_modes must not be empty")
    invalid = set(normalized) - set(VALID_EXECUTION_MODES)
    if invalid:
        raise ValueError(f"Unsupported execution modes: {sorted(invalid)}")
    return normalized


class TaskRegistry:
    """Unified registry for scheduler task definitions."""

    def __init__(
        self,
        context: AppContext,
        *,
        api_task_binder: Callable[..., TaskDefinition] | None = None,
    ):
        self.context = context
        self._api_task_binder = api_task_binder
        self._handlers: dict[str, TaskDefinition] = {}

    def configure_api_task_binder(self, binder: Callable[..., TaskDefinition]) -> None:
        """Supply a host adapter unless one was explicitly configured."""
        if self._api_task_binder is None:
            self._api_task_binder = binder

    @property
    def handlers(self) -> dict[str, TaskDefinition]:
        """Return the mapping of registered task definitions."""
        return self._handlers

    def get_task_definition(self, name: str) -> TaskDefinition | None:
        """Return the active ``TaskDefinition`` for ``name`` if available."""
        entry = self._handlers.get(name)
        if entry is None:
            return None
        if entry.owner != "application" and self.context is not None:
            try:
                self.context.events.check_owner(entry.owner, entry.generation)
            except RuntimeError:
                self._handlers.pop(name, None)
                return None
        return entry

    def available(self, name: str) -> bool:
        """Return whether a task definition exists and its owning plugin is active."""
        return self.get_task_definition(name) is not None

    def remove_owner(self, owner: str) -> None:
        """Remove all scheduled task definitions registered by ``owner``."""
        for name, entry in list(self._handlers.items()):
            if entry.owner == owner:
                self._handlers.pop(name, None)

    def register(
        self,
        name: str,
        handler: Callable[..., Awaitable[Any]],
        *,
        owner: str = "application",
        generation: int = 0,
        options_model: type[BaseModel] | None = None,
        target_model: Any = _UNSET,
        execution_modes: tuple[str, ...] | list[str] | None = None,
        fan_out: bool = True,
        timeout_seconds: float | None = 300,
        requires_server_lock: bool | None = None,
        with_context: bool = False,
        manage_server_lock: bool | None = None,
        exclude_unset_options: bool = False,
        reconcile_handler: Callable[[Any, str], Awaitable[bool]] | None = None,
        options_validator: (
            Callable[[Any, dict[str, Any] | None, dict[str, Any]], None] | None
        ) = None,
        description: str = "",
        api_method_name: str | None = None,
    ) -> TaskDefinition:
        """Register an async scheduled task handler in the unified task registry."""
        if not inspect.iscoroutinefunction(handler):
            raise TypeError("Scheduled task handlers must be async functions")

        if owner.startswith("plugin:"):
            plugin_prefix = owner.removeprefix("plugin:")
            if ":" not in name and re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
                name = f"{plugin_prefix}:{name}"

        if (
            not re.fullmatch(r"[a-zA-Z0-9_.-]+:[a-zA-Z0-9_.-]+", name)
            or len(name) > 160
        ):
            raise ValueError(
                "Scheduled task names require a namespace and name within 160 characters"
            )
        if owner.startswith("plugin:") and not name.startswith(
            owner.removeprefix("plugin:") + ":"
        ):
            raise ValueError("Scheduled task names must use the plugin namespace")
        if name in self._handlers and self.available(name):
            raise ValueError("Scheduled task is already registered")

        handler_sig: inspect.Signature | None = None
        try:
            handler_sig = inspect.signature(handler)
        except (ValueError, TypeError):
            handler_sig = None

        if options_model is None and handler_sig is not None:
            opt_param = handler_sig.parameters.get("options")
            if (
                opt_param is not None
                and inspect.isclass(opt_param.annotation)
                and issubclass(opt_param.annotation, BaseModel)
            ):
                options_model = opt_param.annotation
            if not with_context and "execution_context" in handler_sig.parameters:
                with_context = True

        resolved_target_model: type[BaseModel] | None
        if target_model is _UNSET:
            if handler_sig is not None and "server_name" in handler_sig.parameters:
                resolved_target_model = ServerTargetModel
            else:
                resolved_target_model = None
        else:
            resolved_target_model = target_model

        if options_model is not None and (
            not inspect.isclass(options_model)
            or not issubclass(options_model, BaseModel)
        ):
            raise TypeError("Task options_model must be a Pydantic model class")
        if resolved_target_model is not None and (
            not inspect.isclass(resolved_target_model)
            or not issubclass(resolved_target_model, BaseModel)
        ):
            raise TypeError("Task target_model must be a Pydantic model class")
        if timeout_seconds is not None and (
            type(timeout_seconds) not in (int, float)
            or not 1 <= timeout_seconds <= 86400
        ):
            raise ValueError("Task timeout must be from 1 through 86400 seconds")
        if options_model is not None:
            options_model.model_json_schema()
        if resolved_target_model is not None:
            resolved_target_model.model_json_schema()

        normalized_modes = _normalize_execution_modes(
            execution_modes, target_model=resolved_target_model, fan_out=fan_out
        )

        if requires_server_lock is None:
            resources = extract_target_resources(resolved_target_model)
            requires_server_lock = "servers" in resources.values()

        effective_manage_lock = (
            requires_server_lock if manage_server_lock is None else manage_server_lock
        )
        definition = TaskDefinition(
            name=name,
            handler=handler,
            owner=owner,
            generation=generation,
            options_model=options_model,
            target_model=resolved_target_model,
            execution_modes=normalized_modes,
            fan_out=fan_out,
            timeout_seconds=timeout_seconds,
            requires_server_lock=requires_server_lock,
            with_context=with_context,
            manage_server_lock=effective_manage_lock,
            exclude_unset_options=exclude_unset_options,
            reconcile_handler=reconcile_handler,
            options_validator=options_validator,
            description=description,
            api_method_name=api_method_name,
        )
        self._handlers[name] = definition
        return definition

    def register_api_task(
        self,
        name: str,
        api_function: Callable[..., Any] | str,
        *,
        owner: str = "application",
        generation: int = 0,
        options_model: type[BaseModel] | None = None,
        target_model: Any = _UNSET,
        execution_modes: tuple[str, ...] | list[str] | None = None,
        fan_out: bool = True,
        default_options: dict[str, Any] | None = None,
        slot_field: str | None = None,
        timeout_seconds: float | None = 300,
        requires_server_lock: bool | None = None,
        manage_server_lock: bool = False,
        exclude_unset_options: bool = True,
        reconcile_handler: Callable[[Any, str], Awaitable[bool]] | None = None,
        options_validator: (
            Callable[[Any, dict[str, Any] | None, dict[str, Any]], None] | None
        ) = None,
        description: str = "",
        failure_message: str | None = None,
    ) -> TaskDefinition:
        """Register an API task through the host-supplied binding adapter."""
        if self._api_task_binder is None:
            raise RuntimeError("No API task binder is configured for this registry")
        return self._api_task_binder(
            self,
            name,
            api_function,
            owner=owner,
            generation=generation,
            options_model=options_model,
            target_model=target_model,
            execution_modes=execution_modes,
            fan_out=fan_out,
            default_options=default_options,
            slot_field=slot_field,
            timeout_seconds=timeout_seconds,
            requires_server_lock=requires_server_lock,
            manage_server_lock=manage_server_lock,
            exclude_unset_options=exclude_unset_options,
            reconcile_handler=reconcile_handler,
            options_validator=options_validator,
            description=description,
            failure_message=failure_message,
        )
