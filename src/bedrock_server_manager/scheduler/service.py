"""Lifecycle-owned multi-target scheduler, planner, coordinator, and background loop."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from ..error import InvalidServerNameError, ResourceNotFoundError, UserInputError
from ..foundation import timezones
from ..foundation.concurrency import run_in_thread
from ..foundation.logging import RepeatedFailureReporter
from ..foundation.serialization import to_plain_json_data
from ..foundation.timezones import resolve_timezone, schedule_timezones
from .coordinator import ExecutionGroupCoordinator, TargetNotFoundError
from .engine import occurrences, signature
from .planner import ExecutionPlanner
from .protocols import ScheduleRepositoryProtocol, TaskExecutorProtocol
from .targets import (
    TargetAdapterRegistry,
    TargetOption,
    register_builtin_target_adapters,
)
from .tasks import TaskDefinition, TaskRegistry, build_handler_kwargs

if TYPE_CHECKING:
    from ..models.scheduler import (
        ExecutionGroupDetail,
        ListExecutionGroupsResponse,
        ListSchedulesResponse,
        ListTargetOptionsResponse,
    )

logger = logging.getLogger(__name__)


_MAX_TRANSIENT_LOOP_RETRIES = 5


def _is_transient_scheduler_error(error: BaseException) -> bool:
    """Return ``True`` for transient database, OS, or timeout errors."""
    if isinstance(error, (OSError, TimeoutError, ConnectionError)):
        return True
    return any("sqlalchemy" in cls.__module__ for cls in type(error).__mro__)


def _schedule_targets_server(config: dict[str, Any], server_name: str) -> bool:
    targets = config.get("targets")
    if isinstance(targets, dict):
        servers = targets.get("servers")
        if isinstance(servers, list):
            return server_name in servers
    return False


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (ValueError, TypeError):
        return None


class Scheduler:
    """Manage multi-target scheduled tasks and the background execution loop."""

    def __init__(
        self,
        context: Any = None,
        *,
        repository: ScheduleRepositoryProtocol | None = None,
        task_registry: TaskRegistry | None = None,
        target_registry: TargetAdapterRegistry | None = None,
        register_builtins: bool = True,
        target_resolver: Callable[[str], Any] | None = None,
        readiness_check: Callable[[], bool] | None = None,
        task_executor: TaskExecutorProtocol | None = None,
        lock_provider: Callable[[str], AbstractAsyncContextManager[Any]] | None = None,
        contention_check: Callable[[str], bool] | None = None,
        idle_maintenance: Callable[[Any], Awaitable[None]] | None = None,
        target_enumerator: Callable[[], Iterable[str]] | None = None,
        runtime_observer: Callable[[dict[str, Any]], None] | None = None,
        default_timezone: str = "UTC",
        max_concurrency: int = 4,
        poll_interval_seconds: float = 60,
        max_fan_out: int = 250,
    ):
        self._log_failures = RepeatedFailureReporter(logging.getLogger(__name__))
        self.context = context
        self._repository = repository
        self._target_resolver = target_resolver
        self._readiness_check = readiness_check
        self._task_executor = task_executor
        self._lock_provider = lock_provider
        self._contention_check = contention_check
        self._idle_maintenance = idle_maintenance
        self._target_enumerator = target_enumerator
        self._runtime_observer = runtime_observer
        self._default_timezone = default_timezone
        self.task: asyncio.Task[Any] | None = None
        self._limit = max_concurrency
        self._interval = poll_interval_seconds
        self._max_fan_out = max_fan_out
        self._wake = asyncio.Event()
        self.tasks = (
            task_registry if task_registry is not None else TaskRegistry(context)
        )
        self._handlers = self.tasks.handlers
        self.targets = (
            target_registry
            if target_registry is not None
            else TargetAdapterRegistry(context)
        )
        if target_registry is None:
            register_builtin_target_adapters(
                self.targets,
                server_enumerator=target_enumerator,
                server_resolver=target_resolver,
                server_lock_provider=lock_provider,
                server_contention_check=contention_check,
            )
        self.planner = ExecutionPlanner(max_fan_out=max_fan_out)
        self._coordinator: ExecutionGroupCoordinator | None = None
        self._settings_lock = asyncio.Lock()
        self._migration_lock = asyncio.Lock()
        self._last_idle_maintenance_at: float = 0.0
        self._last_retention_maintenance_at: float = time.monotonic()
        self._jobs: dict[str, asyncio.Task[Any]] = {}
        self.last_tick_at: float | None = None
        self._last_tick_monotonic: float | None = None
        self.last_error_type: str | None = None
        if register_builtins:
            self._register_builtin_tasks()

    @property
    def repository(self) -> ScheduleRepositoryProtocol:
        if self._repository is not None:
            return self._repository
        return cast(ScheduleRepositoryProtocol, self.context.storage.scheduler_repo)

    @property
    def coordinator(self) -> ExecutionGroupCoordinator:
        if self._coordinator is None:
            self._coordinator = ExecutionGroupCoordinator(
                self.repository,
                execute_target=self._execute_target_unit,
                check_contention=self._check_target_contention,
                on_wake=self._wake.set,
                max_concurrency=self._limit,
            )
        return self._coordinator

    def _register_builtin_tasks(self) -> None:
        """Register core backup/restore, server management, and system tasks."""
        from .builtin import register_builtin_tasks

        register_builtin_tasks(self)

    def _resolve_server(self, target_name: str) -> Any:
        if self._target_resolver is not None:
            return self._target_resolver(target_name)
        return self.context.get_server(target_name, require_installation=False)

    def _extract_server_name(
        self, target_payload: dict[str, Any] | None, definition: TaskDefinition
    ) -> str | None:
        if not isinstance(target_payload, dict):
            return None
        for field_name, resource_type in definition.target_resources().items():
            if resource_type == "servers":
                val = target_payload.get(field_name)
                if isinstance(val, str) and val:
                    return val
        candidate = target_payload.get("servers")
        if isinstance(candidate, str) and candidate:
            return candidate
        return None

    def _check_target_contention(
        self, target_exec: dict[str, Any], definition: TaskDefinition
    ) -> bool:
        server_name = self._extract_server_name(
            target_exec.get("target_payload"), definition
        )
        if not server_name:
            return False
        adapter = self.targets.get("servers")
        if adapter is not None and adapter.contention_check is not None:
            return bool(adapter.contention_check(self.context, server_name))
        if self._contention_check is not None:
            return bool(self._contention_check(server_name))
        return False

    async def configurations(
        self, server_name: str | None = None
    ) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
        async with self._migration_lock:
            return await self._configurations(server_name)

    async def _configurations(
        self, server_name: str | None = None
    ) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
        rows = await self.repository.list()
        return {
            name: (config, state)
            for name, config, state in rows
            if server_name is None or _schedule_targets_server(config, server_name)
        }

    async def _find_missing_targets(
        self, config: dict[str, Any], definition: TaskDefinition | None
    ) -> list[str]:
        if definition is None or definition.target_model is None:
            return []
        raw_targets = config.get("targets")
        if not isinstance(raw_targets, dict):
            return ["<missing targets>"]
        missing: list[str] = []
        resources = definition.target_resources()
        for field_name, resource_type in resources.items():
            selected = raw_targets.get(field_name)
            if not isinstance(selected, list):
                continue
            adapter = self.targets.get(resource_type)
            if adapter is None:
                missing.append(f"{resource_type}:<adapter unavailable>")
                continue
            try:
                available_ids = {
                    opt.id for opt in await self.targets.enumerate(resource_type)
                }
            except Exception:
                missing.append(f"{resource_type}:<enumeration failed>")
                continue
            for item in selected:
                if str(item) not in available_ids:
                    missing.append(f"{resource_type}:{item}")
        return missing

    async def snapshot(self, server_name: str | None = None) -> "ListSchedulesResponse":
        from ..models.scheduler import (
            ExecutionGroupSummary,
            ListSchedulesResponse,
            ScheduleConfigurationView,
            ScheduleEntry,
        )

        entries = []
        definitions = await self.configurations(server_name)
        recent_groups = await self.repository.recent_execution_groups(
            definitions.keys(), limit=10
        )
        now = datetime.now(timezone.utc)
        for name, (config, record) in definitions.items():
            definition = self.tasks.get_task_definition(config["task"])
            available = definition is not None
            missing_targets: list[str] = []
            if definition is not None:
                try:
                    missing_targets = await self._find_missing_targets(
                        config, definition
                    )
                    # A schedule is unavailable if ALL targets are missing;
                    # partial missing targets surface via missing_targets warning.
                    if missing_targets and definition.target_model is not None:
                        try:
                            units = self.planner.expand_units(
                                definition, config.get("targets")
                            )
                            missing = set(missing_targets)
                            if "<missing targets>" in missing:
                                raise ValueError("Target selection is missing")
                            resources = definition.target_resources()

                            def unit_available(unit: dict[str, Any] | None) -> bool:
                                if unit is None:
                                    return False
                                for field, resource in resources.items():
                                    selected = unit.get(field)
                                    if selected is None:
                                        continue
                                    ids = (
                                        selected
                                        if isinstance(selected, list)
                                        else [selected]
                                    )
                                    if (
                                        f"{resource}:<adapter unavailable>" in missing
                                        or f"{resource}:<enumeration failed>" in missing
                                        or any(
                                            f"{resource}:{item}" in missing
                                            for item in ids
                                        )
                                    ):
                                        return False
                                return True

                            available = any(unit_available(unit) for _, unit in units)
                        except Exception:
                            available = False
                except Exception as error:
                    self._log_failures.report(
                        "availability", "Scheduler %s failed: %s", error
                    )
                    available = False
            try:
                slots = occurrences(config, now)
            except (ValueError, KeyError):
                slots, available = [], False
            future = [slot for slot in slots if slot > now]
            groups = [ExecutionGroupSummary(**g) for g in recent_groups.get(name, [])]
            latest_group = groups[0] if groups else None
            last_status = (
                latest_group.status
                if latest_group is not None
                else record.get("status")
            )
            last_error = (
                latest_group.error if latest_group is not None else record.get("error")
            )
            entries.append(
                ScheduleEntry(
                    schedule_id=name,
                    configuration=ScheduleConfigurationView.model_validate(config),
                    available=available,
                    missing_targets=missing_targets,
                    next_run_at=(
                        future[0].isoformat()
                        if future and config["enabled"] and available
                        else None
                    ),
                    last_status=last_status,
                    last_success_at=record.get("last_success_at"),
                    last_error=last_error,
                    attempts=record.get("attempts", 0),
                    recent_groups=groups,
                    revision=signature(config),
                    next_attempt_at=None,
                    retry_exhausted=(
                        last_status in ("failed", "partial", "interrupted")
                        and record.get("attempts", 0) >= 3
                    )
                    or record.get("blocked_reason") == "retry_expired",
                    blocked_reason=record.get("blocked_reason"),
                    last_evaluated_at=record.get("last_evaluated_at"),
                )
            )
        available_handlers = [
            name for name in list(self._handlers) if self.tasks.available(name)
        ]
        types = sorted(available_handlers)

        return ListSchedulesResponse(
            schedules=entries,
            task_types=types,
            task_definitions={
                name: entry.to_metadata()
                for name, entry in list(self._handlers.items())
                if self.tasks.available(name)
            },
            target_adapters=self.targets.list_metadata(),
            server_time=now.isoformat(),
            host_timezone=datetime.now().astimezone().tzname(),
            timezone_database_available=timezones.timezone_database_available(),
            timezones=await run_in_thread(schedule_timezones),
        )

    async def save(self, request) -> None:
        task = request.configuration.task
        definition = self.tasks.get_task_definition(task)
        if definition is None:
            raise UserInputError(f"Unknown or unavailable scheduled task '{task}'")

        validated_targets = self.planner.validate_targets(
            definition, request.configuration.targets
        )
        self.planner.validate_execution(
            definition, request.configuration.execution.model_dump()
        )
        # Verify fan-out limit and target existence on save.
        self.planner.expand_units(definition, validated_targets)
        if validated_targets is not None:
            for field_name, resource_type in definition.target_resources().items():
                selected = validated_targets.get(field_name)
                if not isinstance(selected, list):
                    continue
                adapter = self.targets.get(resource_type)
                if adapter is None:
                    raise UserInputError(
                        f"Target resource adapter '{resource_type}' is unavailable"
                    )
                for target_id in selected:
                    try:
                        await self.targets.resolve(resource_type, str(target_id))
                    except Exception as error:
                        raise UserInputError(
                            f"Unknown target '{target_id}' for resource '{resource_type}'"
                        ) from error

        options = request.configuration.options
        checked_options = dict(options)
        if definition.options_validator is not None:
            definition.options_validator(self, validated_targets, checked_options)
        elif definition.options_model is not None:
            try:
                validated_model = definition.options_model.model_validate_json(
                    json.dumps(checked_options), strict=True
                )
                if definition.exclude_unset_options:
                    checked_options = json.loads(
                        validated_model.model_dump_json(exclude_unset=True)
                    )
                else:
                    checked_options = to_plain_json_data(validated_model)
            except ValueError as error:
                raise UserInputError(
                    "Invalid scheduled plugin task options"
                    if definition.owner.startswith("plugin:")
                    else "Invalid scheduled task options"
                ) from error

        configuration = request.configuration.model_copy(
            update={"targets": validated_targets, "options": checked_options}
        )

        async with self._settings_lock:
            rows = await self.configurations()
            previous = rows.get(request.schedule_id)
            if "timezone" not in request.configuration.model_fields_set:
                zone = (
                    previous[0]["timezone"]
                    if previous
                    else (
                        self.context.settings.get(
                            "general.timezone", self._default_timezone
                        )
                        if self.context is not None
                        else self._default_timezone
                    )
                )
                configuration = configuration.model_copy(update={"timezone": zone})
            if previous is None and len(rows) >= 500:
                raise UserInputError("At most 500 schedules may be configured")
            if (
                previous is not None
                and (
                    self.coordinator.is_schedule_active(request.schedule_id)
                    or await self.repository.has_active_group(request.schedule_id)
                )
                and configuration.targets != previous[0].get("targets")
            ):
                raise UserInputError(
                    "Wait for the active schedule run to finish before changing its targets"
                )
            await self.repository.save(request.schedule_id, configuration.model_dump())
            self._wake.set()

    async def delete(self, name: str) -> None:
        async with self._settings_lock:
            if self.coordinator.is_schedule_active(name) or (
                await self.repository.has_active_group(name)
            ):
                raise UserInputError(
                    "Wait for the active schedule run to finish before removing it"
                )
            await self.repository.delete(name)
            self._wake.set()

    async def control(self, request) -> None:
        """Execute revision-checked schedule controls (run_now, pause, resume, retry)."""
        async with self._settings_lock:
            rows = await self.configurations()
            previous = rows.get(request.schedule_id)
            if previous is None:
                raise UserInputError("Schedule does not exist")
            config, _ = previous
            if request.revision is not None and signature(config) != request.revision:
                raise UserInputError("Schedule changed; refresh before trying again")

            if request.action in ("pause", "resume"):
                configuration = dict(config, enabled=request.action == "resume")
                await self.repository.save(request.schedule_id, configuration)
                self._wake.set()
                return

            definition = self.tasks.get_task_definition(config["task"])
            if definition is None:
                raise UserInputError("Scheduled task handler is unavailable")

            if request.action == "retry":
                groups = await self.repository.list_execution_groups(
                    request.schedule_id, limit=1
                )
                if not groups:
                    raise UserInputError("No failed run is available to retry")
                await self.repository.retry_execution_group(groups[0]["group_id"])
                self._wake.set()
                return

            # run_now
            overlap_policy = (config.get("execution") or {}).get(
                "overlap_policy", "skip"
            )
            has_active = self.coordinator.is_schedule_active(request.schedule_id) or (
                await self.repository.has_active_group(request.schedule_id)
            )
            if has_active and overlap_policy == "skip":
                raise UserInputError(
                    "Schedule is already running; wait for completion or change overlap_policy"
                )
            if has_active and overlap_policy == "queue":
                if await self.repository.count_pending_groups(request.schedule_id) >= 1:
                    raise UserInputError("A queued run is already pending")

            from ..events.bus import current_correlation_id

            now = datetime.now(timezone.utc)
            slot = "manual:" + uuid4().hex
            plan = self.planner.plan(
                request.schedule_id,
                config,
                definition,
                slot=slot,
                trigger_type="manual",
                now=now,
            )
            await self.repository.create_execution_group(
                request.schedule_id,
                group_id=plan.group_id,
                slot=plan.slot,
                trigger_type=plan.trigger_type,
                execution_mode=plan.execution_mode,
                delay_seconds=plan.delay_seconds,
                max_concurrency=plan.max_concurrency,
                continue_on_failure=plan.continue_on_failure,
                targets=[t.to_repo_dict() for t in plan.targets],
                status="pending",
                correlation_id=current_correlation_id(),
                task_name=plan.task_name,
                options_snapshot=plan.options_snapshot,
                config_revision=plan.config_revision,
            )
            self._wake.set()

    async def list_groups(
        self, schedule_id: str, *, limit: int = 20, offset: int = 0
    ) -> "ListExecutionGroupsResponse":
        from ..models.scheduler import (
            ExecutionGroupSummary,
            ListExecutionGroupsResponse,
        )

        rows = await self.configurations()
        if schedule_id not in rows:
            raise UserInputError(f"Schedule '{schedule_id}' does not exist")
        groups = await self.repository.list_execution_groups(
            schedule_id, limit=limit, offset=offset
        )
        return ListExecutionGroupsResponse(
            schedule_id=schedule_id,
            groups=[ExecutionGroupSummary(**g) for g in groups],
        )

    @staticmethod
    def _public_group_detail(group: dict[str, Any]) -> "ExecutionGroupDetail":
        from ..models.scheduler import ExecutionGroupDetail

        cleaned_targets = [
            {k: v for k, v in t.items() if k not in ("lease", "lease_expires_at")}
            for t in group.get("targets", [])
        ]
        return ExecutionGroupDetail(**{**group, "targets": cleaned_targets})

    async def get_group(self, group_id: str) -> "ExecutionGroupDetail":
        group = await self.repository.get_execution_group(group_id)
        if group is None:
            raise UserInputError(f"Execution group '{group_id}' does not exist")
        return self._public_group_detail(group)

    async def retry_group(self, group_id: str) -> "ExecutionGroupDetail":
        async with self._settings_lock:
            updated = await self.repository.retry_execution_group(group_id)
            self._wake.set()
            return self._public_group_detail(updated)

    async def control_group(self, request) -> "ExecutionGroupDetail":
        """Pause, resume, or cancel an execution group."""
        async with self._settings_lock:
            if request.action == "pause":
                updated = await self.repository.pause_execution_group(request.group_id)
            elif request.action == "resume":
                updated = await self.repository.resume_execution_group(request.group_id)
                self._wake.set()
            elif request.action == "cancel":
                self.coordinator.cancel_group(request.group_id)
                updated = await self.repository.cancel_execution_group(request.group_id)
                self._wake.set()
            else:
                raise UserInputError(
                    f"Unsupported execution group action '{request.action}'"
                )
            return self._public_group_detail(updated)

    async def list_targets(self, resource_type: str) -> "ListTargetOptionsResponse":
        from ..models.scheduler import ListTargetOptionsResponse

        adapter = self.targets.get(resource_type)
        if adapter is None:
            raise UserInputError(f"Unknown target resource type '{resource_type}'")
        options: list[TargetOption] = await self.targets.enumerate(resource_type)
        return ListTargetOptionsResponse(
            resource_type=adapter.resource_type,
            label=adapter.label,
            description=adapter.description,
            options=options,
        )

    @contextmanager
    def _owned_task(self, definition: TaskDefinition) -> Iterator[None]:
        manager = self.context._plugin_manager if self.context is not None else None
        current = asyncio.current_task()
        plugin_name = definition.owner.removeprefix("plugin:")
        if definition.owner.startswith("plugin:") and self.context is not None:
            self.context.events.check_owner(definition.owner, definition.generation)
            if manager and not manager.accepts_owned_work(plugin_name):
                raise RuntimeError("Scheduled task owner is unloading")
        plugin_tasks = (
            manager.plugin_tasks.setdefault(plugin_name, [])
            if manager and definition.owner.startswith("plugin:")
            else []
        )
        added = current is not None and current not in plugin_tasks
        if added and current is not None:
            plugin_tasks.append(current)
        try:
            yield
        finally:
            if added and current in plugin_tasks:
                plugin_tasks.remove(current)

    async def _execute_target_unit(
        self,
        group: dict[str, Any],
        target_exec: dict[str, Any],
        config: dict[str, Any],
        definition: TaskDefinition,
    ) -> None:
        with self._owned_task(definition):
            async with (
                asyncio.timeout(definition.timeout_seconds)
                if definition.timeout_seconds is not None
                else nullcontext()
            ):
                await self._execute_target_unit_inner(
                    group, target_exec, config, definition
                )

    async def _execute_target_unit_inner(
        self,
        group: dict[str, Any],
        target_exec: dict[str, Any],
        config: dict[str, Any],
        definition: TaskDefinition,
    ) -> None:
        from ..events.bus import current_correlation_id

        started = time.monotonic()
        failure: BaseException | None = None
        target_payload = target_exec.get("target_payload")
        server_name = self._extract_server_name(target_payload, definition)
        resolved_server: Any = None

        # Resolve every configured target resource via TargetAdapterRegistry.
        if definition.target_model is not None and isinstance(target_payload, dict):
            resources = definition.target_resources()
            if definition.fan_out:
                for field_name, resource_type in resources.items():
                    target_id = target_payload.get(field_name)
                    if target_id is None:
                        continue
                    try:
                        resolved = await self.targets.resolve(
                            resource_type, str(target_id)
                        )
                    except (
                        LookupError,
                        FileNotFoundError,
                        ResourceNotFoundError,
                        InvalidServerNameError,
                    ) as exc:
                        raise TargetNotFoundError(
                            f"Target '{target_id}' ({resource_type}) not found"
                        ) from exc
                    if resource_type == "servers":
                        resolved_server = resolved
            else:
                for field_name, resource_type in resources.items():
                    selected_ids = target_payload.get(field_name)
                    if not isinstance(selected_ids, list):
                        continue
                    for tid in selected_ids:
                        try:
                            await self.targets.resolve(resource_type, str(tid))
                        except (
                            LookupError,
                            FileNotFoundError,
                            ResourceNotFoundError,
                            InvalidServerNameError,
                        ) as exc:
                            raise TargetNotFoundError(
                                f"Target '{tid}' ({resource_type}) not found"
                            ) from exc

        if definition.owner.startswith("plugin:") and self.context is not None:
            self.context.events.check_owner(definition.owner, definition.generation)
            manager = self.context._plugin_manager
            if manager and not manager.accepts_owned_work(
                definition.owner.removeprefix("plugin:")
            ):
                raise RuntimeError("Scheduled task owner is unloading")

        # Reconcile on retry/recovery before re-executing external side effects.
        if (
            definition.reconcile_handler is not None
            and (
                int(target_exec.get("attempts", 1)) > 1
                or int(target_exec.get("retry_count", 0)) > 0
            )
            and await definition.reconcile_handler(
                resolved_server, target_exec["idempotency_key"]
            )
        ):
            return

        task_name = str(group.get("task_name") or config["task"])
        raw_options = (
            group["options_snapshot"]
            if group.get("options_snapshot") is not None
            else config.get("options", {})
        )
        options = dict(raw_options)
        if definition.options_model is not None:
            validated = definition.options_model.model_validate_json(
                json.dumps(options), strict=True
            )
            if definition.exclude_unset_options:
                options = json.loads(validated.model_dump_json(exclude_unset=True))
            else:
                options = to_plain_json_data(validated)

        execution_context = {
            "slot": group["slot"],
            "group_id": group["group_id"],
            "execution_id": target_exec["execution_id"],
            "target_key": target_exec["target_key"],
            "idempotency_key": target_exec["idempotency_key"],
            "attempt": int(target_exec.get("attempts", 1)),
            "retry_count": int(target_exec.get("retry_count", 0)),
            "correlation_id": current_correlation_id(),
        }

        op_scope = (
            self.context.events.operations.scope(
                "scheduler.run", server_name=server_name
            )
            if self.context is not None
            else nullcontext()
        )
        with op_scope as operation:
            try:
                lock_cm: Any = nullcontext()
                if definition.manage_server_lock and server_name is not None:
                    if self._lock_provider is not None:
                        lock_cm = self._lock_provider(server_name)
                    elif resolved_server is not None and hasattr(
                        resolved_server, "operation_lock"
                    ):
                        lock_cm = resolved_server.operation_lock
                    else:
                        raise RuntimeError(
                            f"Scheduled task '{task_name}' requires an operation lock, "
                            f"but server '{server_name}' does not provide one."
                        )

                async with lock_cm:
                    if self._task_executor is not None:
                        unit_arg: Any = (
                            server_name
                            if server_name is not None
                            and isinstance(target_payload, dict)
                            and len(target_payload) == 1
                            else target_payload
                        )
                        await self._task_executor.execute(
                            task_name,
                            unit_arg,
                            options=options,
                            execution_context=execution_context,
                        )
                    else:
                        kwargs = build_handler_kwargs(
                            definition,
                            target_payload=target_payload,
                            raw_targets=config.get("targets"),
                            server_name=server_name,
                            options=options,
                            execution_context=execution_context,
                        )
                        await definition.handler(**kwargs)
            except BaseException as exc:
                failure = exc
                raise
            finally:
                if (
                    self.context is not None
                    and getattr(self.context, "_diagnostics", None) is not None
                ):
                    self.context._diagnostics.record(
                        "scheduler",
                        task_name,
                        started=started,
                        error=failure,
                        correlation_id=current_correlation_id(),
                        operation_id=(
                            operation.snapshot.operation_id
                            if operation is not None
                            else None
                        ),
                        owner=definition.owner,
                    )

    async def _evaluate_due_schedules(
        self,
        definitions: dict[str, tuple[dict[str, Any], dict[str, Any]]],
        now: datetime,
    ) -> None:
        """Evaluate every enabled schedule and materialize new ExecutionGroups when due."""
        from ..events.bus import current_correlation_id

        for schedule_id, (config, record) in definitions.items():
            if not config.get("enabled", False):
                continue
            try:
                definition = self.tasks.get_task_definition(config["task"])
                if definition is None:
                    raise ValueError("handler_unavailable")
                await run_in_thread(resolve_timezone, config["timezone"])

                if record.get("blocked_reason") == "preparation_failed":

                    def _clear_prep(current, state):
                        if current == config:
                            state.update(blocked_reason=None, error=None)

                    await self.repository.mutate(schedule_id, _clear_prep)

                activated = _parse_iso(record.get("activated_at")) or now
                is_once = config.get("schedule_kind") == "once"
                due = [
                    slot
                    for slot in occurrences(config, now)
                    if (slot <= now if is_once else activated <= slot <= now)
                ]
                if not due:
                    continue
                occurrence = due[-1]
                slot = f"schedule:{schedule_id}:{signature(config)}:{occurrence.isoformat()}"
                completed_slots = record.get("completed_slots", [])
                if slot in completed_slots or record.get("last_planned_slot") == slot:
                    continue

                if not config.get("catch_up", True) and (now - occurrence) > timedelta(
                    seconds=120
                ):

                    def _mark_missed(current, state):
                        if signature(current) == signature(config):
                            state.update(
                                slot=slot,
                                last_planned_slot=slot,
                                status="skipped",
                                blocked_reason="missed_occurrence",
                                error=None,
                                last_evaluated_at=now.isoformat(),
                            )
                            state["completed_slots"] = (
                                state.get("completed_slots", []) + [slot]
                            )[-32:]

                    await self.repository.mutate(schedule_id, _mark_missed)
                    continue

                overlap_policy = (config.get("execution") or {}).get(
                    "overlap_policy", "skip"
                )
                has_active = self.coordinator.is_schedule_active(schedule_id) or (
                    await self.repository.has_active_group(schedule_id)
                )
                if has_active:
                    if overlap_policy == "skip":

                        def _mark_overlap_skip(current, state):
                            if signature(current) == signature(config):
                                state.update(
                                    last_planned_slot=slot,
                                    last_evaluated_at=now.isoformat(),
                                )
                                state["completed_slots"] = (
                                    state.get("completed_slots", []) + [slot]
                                )[-32:]

                        await self.repository.mutate(schedule_id, _mark_overlap_skip)
                        await self.repository.create_execution_group(
                            schedule_id,
                            group_id=uuid4().hex,
                            slot=slot,
                            trigger_type="scheduled",
                            execution_mode=(config.get("execution") or {}).get(
                                "mode", "parallel"
                            ),
                            delay_seconds=int(
                                (config.get("execution") or {}).get("delay_seconds", 0)
                            ),
                            max_concurrency=(config.get("execution") or {}).get(
                                "max_concurrency"
                            ),
                            continue_on_failure=bool(
                                (config.get("execution") or {}).get(
                                    "continue_on_failure", True
                                )
                            ),
                            targets=[],
                            status="skipped",
                            correlation_id=current_correlation_id(),
                            error="Skipped due to active overlapping run (overlap_policy=skip).",
                            task_name=config["task"],
                            options_snapshot=dict(config.get("options") or {}),
                            config_revision=signature(config),
                        )
                        continue
                    elif overlap_policy == "queue":
                        if await self.repository.count_pending_groups(schedule_id) >= 1:
                            continue

                plan = self.planner.plan(
                    schedule_id,
                    config,
                    definition,
                    slot=slot,
                    trigger_type="scheduled",
                    now=now,
                )
                if hasattr(self.repository, "plan_scheduled_execution_group"):
                    await self.repository.plan_scheduled_execution_group(
                        schedule_id,
                        group_id=plan.group_id,
                        slot=plan.slot,
                        trigger_type=plan.trigger_type,
                        execution_mode=plan.execution_mode,
                        delay_seconds=plan.delay_seconds,
                        max_concurrency=plan.max_concurrency,
                        continue_on_failure=plan.continue_on_failure,
                        targets=[t.to_repo_dict() for t in plan.targets],
                        status="pending",
                        correlation_id=current_correlation_id(),
                        task_name=plan.task_name,
                        options_snapshot=plan.options_snapshot,
                        config_revision=plan.config_revision,
                        evaluated_at=now.isoformat(),
                        config_matcher=lambda current, expected=signature(
                            config
                        ): signature(current)
                        == expected,
                    )
                else:
                    await self.repository.create_execution_group(
                        schedule_id,
                        group_id=plan.group_id,
                        slot=plan.slot,
                        trigger_type=plan.trigger_type,
                        execution_mode=plan.execution_mode,
                        delay_seconds=plan.delay_seconds,
                        max_concurrency=plan.max_concurrency,
                        continue_on_failure=plan.continue_on_failure,
                        targets=[t.to_repo_dict() for t in plan.targets],
                        status="pending",
                        correlation_id=current_correlation_id(),
                        task_name=plan.task_name,
                        options_snapshot=plan.options_snapshot,
                        config_revision=plan.config_revision,
                    )

                    def _record_planned(current, state):
                        if signature(current) == signature(config):
                            state.update(
                                slot=slot,
                                last_planned_slot=slot,
                                last_evaluated_at=now.isoformat(),
                                blocked_reason=None,
                                error=None,
                                active_group_id=plan.group_id,
                            )

                    await self.repository.mutate(schedule_id, _record_planned)
            except asyncio.CancelledError:
                raise
            except Exception:

                def _mark_prep_failed(current, state):
                    if current == config:
                        state.update(
                            blocked_reason="preparation_failed",
                            error="Scheduled work could not be prepared; inspect diagnostics and logs.",
                            last_evaluated_at=now.isoformat(),
                        )

                await self.repository.mutate(schedule_id, _mark_prep_failed)
                logger.warning(
                    "Scheduled work needs attention for '%s'.",
                    schedule_id,
                    exc_info=True,
                )

    async def _reconcile_recovered_targets(
        self, interrupted: list[dict[str, Any]]
    ) -> None:
        """Run optional reconcile_handler for targets interrupted by a prior crash."""
        if not interrupted:
            return
        definitions = await self.configurations()
        now_iso = datetime.now(timezone.utc).isoformat()
        for target_exec in interrupted:
            entry = definitions.get(target_exec["schedule_id"])
            if entry is None:
                continue
            config, _ = entry
            group = await self.repository.get_execution_group(target_exec["group_id"])
            if group is None:
                continue
            task_name = group.get("task_name") or config["task"]
            definition = self.tasks.get_task_definition(task_name)
            if definition is None or definition.reconcile_handler is None:
                continue
            server_name = self._extract_server_name(
                target_exec.get("target_payload"), definition
            )

            async def reconcile(
                task: TaskDefinition, name: str | None, execution: dict[str, Any]
            ) -> None:
                with self._owned_task(task):
                    async with (
                        asyncio.timeout(task.timeout_seconds)
                        if task.timeout_seconds is not None
                        else nullcontext()
                    ):
                        server = (
                            await self.targets.resolve("servers", name)
                            if name
                            else None
                        )
                        if (
                            task.reconcile_handler is not None
                            and await task.reconcile_handler(
                                server, execution["idempotency_key"]
                            )
                        ):
                            await self.repository.reconcile_target_execution(
                                execution["execution_id"], finished_at=now_iso
                            )

            # Do not register the scheduler's long-lived loop as a plugin task:
            # unloading the plugin must only cancel its current reconciliation.
            result = await asyncio.gather(
                reconcile(definition, server_name, target_exec),
                return_exceptions=True,
            )
            if isinstance(result[0], BaseException):
                error = result[0]
                logger.warning(
                    "Startup reconciliation failed for target '%s' (%s)",
                    target_exec.get("target_key"),
                    target_exec.get("execution_id"),
                    exc_info=(type(error), error, error.__traceback__),
                )

    async def _run_history_retention_maintenance(self, now_mono: float) -> None:
        """Periodically enforce configured retention policies for scheduler and player history."""
        if self.context is None:
            return
        last_run = getattr(self, "_last_retention_maintenance_at", None)
        if last_run is not None and now_mono - last_run < 3600.0:
            return
        self._last_retention_maintenance_at = now_mono

        settings = getattr(self.context, "settings", None)
        if settings is None:
            return

        try:
            sched_days = int(settings.get("retention.scheduler_history_days", 30) or 0)
            if sched_days > 0 and hasattr(self.repository, "prune_terminal_groups"):
                cutoff_iso = (
                    datetime.now(timezone.utc) - timedelta(days=sched_days)
                ).isoformat()
                await self.repository.prune_terminal_groups(cutoff_iso=cutoff_iso)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Scheduler history retention pruning failed.", exc_info=True)

        storage = getattr(self.context, "storage", None)
        if storage is not None and hasattr(storage, "prune_retention_history"):
            try:
                await storage.prune_retention_history(
                    player_sessions_days=int(
                        settings.get("retention.player_sessions_days", 90) or 0
                    ),
                    player_name_history_days=int(
                        settings.get("retention.player_name_history_days", 365) or 0
                    ),
                    player_name_history_max_entries=(
                        50
                        if settings.get("retention.player_name_history_max_entries", 50)
                        is None
                        else int(
                            settings.get(
                                "retention.player_name_history_max_entries", 50
                            )
                        )
                    ),
                    player_moderation_events_days=int(
                        settings.get("retention.player_moderation_events_days", 0) or 0
                    ),
                    audit_logs_days=int(
                        settings.get("retention.audit_logs_days", 90) or 0
                    ),
                    auth_events_days=int(
                        settings.get("retention.auth_events_days", 90) or 0
                    ),
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("History retention maintenance failed.", exc_info=True)

    async def _run_idle_maintenance(self) -> None:
        now_mono = time.monotonic()
        if (
            self._last_idle_maintenance_at
            and now_mono - self._last_idle_maintenance_at < max(30.0, self._interval)
        ):
            return
        self._last_idle_maintenance_at = now_mono
        await self._run_history_retention_maintenance(now_mono)
        for name in sorted(self._enumerate_targets()):
            existing = self._jobs.get(name)
            if existing is not None and not existing.done():
                continue

            async def _maintain(target_name: str = name) -> None:
                try:
                    server = self._resolve_server(target_name)
                    if self._idle_maintenance is not None:
                        await self._idle_maintenance(server)
                    elif hasattr(server, "backups"):
                        await server.backups.maintain_backups()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "Backup maintenance failed for '%s'.",
                        target_name,
                        exc_info=True,
                    )

            task = asyncio.create_task(
                _maintain(), name=f"scheduler:maintenance:{name}"
            )
            self._jobs[name] = task

            def _cleanup(
                done: asyncio.Task[Any],
                target_name: str = name,
            ) -> None:
                if self._jobs.get(target_name) is done:
                    self._jobs.pop(target_name, None)

            task.add_done_callback(_cleanup)

    async def tick_once(self, *, now: datetime | None = None) -> None:
        """Execute a single scheduler evaluation and dispatch cycle (useful in tests)."""
        moment = now or datetime.now(timezone.utc)
        definitions = await self.configurations()
        await self._evaluate_due_schedules(definitions, moment)
        active_groups = await self.repository.list_active_groups()
        schedule_configs = {sid: cfg for sid, (cfg, _) in definitions.items()}
        await self.coordinator.dispatch_ready(
            active_groups,
            schedule_configs,
            self.tasks.get_task_definition,
            now=moment,
        )

    async def diagnostic_snapshot(self):
        from ..diagnostics.models import PluginValues, SchedulerDiagnostics

        entries = (
            self.context.state.scheduler.records
            if self.context is not None
            else await self.configurations()
        )
        known_servers = self._enumerate_targets()
        enabled = [
            (config, state)
            for config, state in entries.values()
            if config.get("enabled")
        ]

        def unavailable(config: dict[str, Any]) -> bool:
            definition = self.tasks.get_task_definition(config["task"])
            if definition is None:
                return True
            if definition.target_model is not None:
                targets = config.get("targets")
                if not isinstance(targets, dict):
                    return True
                for field_name, res_type in definition.target_resources().items():
                    if res_type == "servers":
                        servers = targets.get(field_name)
                        if not isinstance(servers, list) or not any(
                            s in known_servers for s in servers
                        ):
                            return True
                    elif not self.targets.available(res_type):
                        return True
            try:
                resolve_timezone(config["timezone"])
            except (ValueError, KeyError):
                return True
            return False

        missing = sum(unavailable(config) for config, _ in enabled)
        active_jobs = self.coordinator.active_count
        observation = SchedulerDiagnostics(
            running=self.task is not None and not self.task.done(),
            schedules=len(entries),
            enabled=len(enabled),
            active_jobs=active_jobs,
            failed=sum(
                (
                    state.get("status") in ("failed", "partial", "interrupted")
                    or state.get("blocked_reason")
                    in ("preparation_failed", "retry_exhausted", "retry_expired")
                )
                for _, state in enabled
            ),
            unavailable=missing,
            last_tick_at=self.last_tick_at,
            tick_age_seconds=(
                max(0.0, time.monotonic() - self._last_tick_monotonic)
                if self._last_tick_monotonic is not None
                else None
            ),
            last_error_type=self.last_error_type,
            timezone_database_available=timezones.timezone_database_available(),
        )

        return PluginValues(
            health=(
                "ok"
                if self.check_health()
                and not observation.failed
                and not observation.unavailable
                and observation.timezone_database_available
                else "degraded"
            ),
            values={
                **{
                    key: value
                    for key, value in observation.model_dump().items()
                    if key not in ("kind", "last_error_type")
                },
                "running_executions": active_jobs,
                "stale_leases": 0,
                "concurrency_limit": self._limit,
                "queued_workers": max(0, active_jobs - self._limit),
            },
            units={"tick_age_seconds": "seconds"},
        )

    def check_health(self) -> bool:
        return (
            self.task is not None
            and not self.task.done()
            and self._last_tick_monotonic is not None
            and time.monotonic() - self._last_tick_monotonic
            < max(180, self._interval * 3)
            and self.last_error_type is None
        )

    def _is_ready(self) -> bool:
        if self._readiness_check is not None:
            return bool(self._readiness_check())
        if self.context is not None:
            from ..services.lifecycle import LifecyclePhase

            return bool(self.context.lifecycle_phase == LifecyclePhase.READY)
        return True

    def _enumerate_targets(self) -> set[str]:
        if self._target_enumerator is not None:
            return set(self._target_enumerator())
        if self.context is not None:
            return set(self.context.state.servers.servers)
        return set()

    def _publish_runtime(self, payload: dict[str, Any]) -> None:
        if self._runtime_observer is not None:
            self._runtime_observer(dict(payload))
        elif self.context is not None:
            self.context.state.runtime.scheduler = payload

    def _update_active_jobs(self) -> None:
        active = self.coordinator.active_count
        if self._runtime_observer is not None:
            self._runtime_observer(
                {
                    "running": self.task is not None and not self.task.done(),
                    "last_tick_at": self.last_tick_at,
                    "active_jobs": active,
                    "last_error_type": self.last_error_type,
                }
            )
        elif self.context is not None:
            self.context.state.runtime.scheduler["active_jobs"] = active

    def start(self) -> None:
        if self.task is None or self.task.done():
            if self.context is not None:
                self._limit = self.context.settings.get(
                    "scheduler.max_concurrent_servers", self._limit
                )
                self._interval = self.context.settings.get(
                    "scheduler.poll_interval_seconds", self._interval
                )
                self._max_fan_out = self.context.settings.get(
                    "scheduler.max_fan_out", self._max_fan_out
                )
                self.planner.max_fan_out = self._max_fan_out
            self.coordinator.set_concurrency_limit(self._limit)
            self.task = asyncio.create_task(self._run(), name="scheduler")

    async def _run(self) -> None:
        try:
            recovered = False
            consecutive_transient_errors = 0
            while True:
                if not self._is_ready():
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=0.1)
                    except TimeoutError:
                        pass
                    self._wake.clear()
                    continue
                try:
                    if not recovered:
                        interrupted = await self.repository.recover()
                        await self._reconcile_recovered_targets(interrupted)
                        recovered = True

                    self.last_tick_at = time.time()
                    self._last_tick_monotonic = time.monotonic()
                    self.last_error_type = None
                    consecutive_transient_errors = 0
                    self._publish_runtime(
                        {
                            "running": True,
                            "last_tick_at": self.last_tick_at,
                            "active_jobs": self.coordinator.active_count,
                            "last_error_type": None,
                        }
                    )

                    now = datetime.now(timezone.utc)
                    definitions = await self.configurations()
                    await self._evaluate_due_schedules(definitions, now)
                    active_groups = await self.repository.list_active_groups()
                    schedule_configs = {
                        sid: cfg for sid, (cfg, _) in definitions.items()
                    }
                    await self.coordinator.dispatch_ready(
                        active_groups,
                        schedule_configs,
                        self.tasks.get_task_definition,
                        now=now,
                    )
                    if self.coordinator.active_count == 0:
                        await self._run_idle_maintenance()
                    self._update_active_jobs()

                    wake_delay = self.coordinator.next_wakeup_delay(
                        active_groups, now, schedule_configs=schedule_configs
                    )
                    timeout = float(self._interval)
                    if wake_delay is not None:
                        timeout = min(timeout, max(0.05, wake_delay))
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    if not _is_transient_scheduler_error(error):
                        raise
                    consecutive_transient_errors += 1
                    self.last_error_type = type(error).__name__
                    self._publish_runtime(
                        {
                            "running": True,
                            "last_tick_at": self.last_tick_at,
                            "active_jobs": self.coordinator.active_count,
                            "last_error_type": self.last_error_type,
                        }
                    )
                    if consecutive_transient_errors > _MAX_TRANSIENT_LOOP_RETRIES:
                        raise
                    backoff = min(60.0, float(2 ** (consecutive_transient_errors - 1)))
                    logger.warning(
                        "Transient scheduler loop error (%s, attempt %d/%d); retrying in %.1fs.",
                        self.last_error_type,
                        consecutive_transient_errors,
                        _MAX_TRANSIENT_LOOP_RETRIES,
                        backoff,
                        exc_info=True,
                    )
                    timeout = backoff

                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=timeout)
                except TimeoutError:
                    pass
                self._wake.clear()
        except Exception as error:
            self.last_error_type = type(error).__name__
            logger.exception("Scheduler loop stopped unexpectedly")
            raise
        finally:
            self._publish_runtime(
                {
                    "running": False,
                    "last_tick_at": self.last_tick_at,
                    "active_jobs": 0,
                    "last_error_type": self.last_error_type,
                }
            )
            await self.coordinator.shutdown()
            await self._shutdown_maintenance_jobs()

    async def _shutdown_maintenance_jobs(self) -> None:
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        self._jobs.clear()

    async def shutdown(self) -> None:
        """Cancel and await the scheduler loop and any active target workers."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None
        if self._coordinator is not None:
            await self._coordinator.shutdown()
        await self._shutdown_maintenance_jobs()

    stop = shutdown
