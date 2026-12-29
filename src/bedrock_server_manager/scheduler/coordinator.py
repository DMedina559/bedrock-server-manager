"""Async coordinator driving multi-target execution groups with crash-safe state."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from ..foundation.logging import log_operation_error
from .protocols import ScheduleRepositoryProtocol
from .runner import LEASE_TTL_SECONDS, DeferredRun
from .tasks import TaskDefinition

logger = logging.getLogger(__name__)

_MAX_AUTO_ATTEMPTS = 3
_RETRY_WINDOW = timedelta(days=1)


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


class TargetNotFoundError(LookupError):
    """Raised when a configured target no longer exists at execution time."""


class ExecutionGroupCoordinator:
    """Coordinate parallel, sequential, and staggered execution of target groups."""

    def __init__(
        self,
        repository: ScheduleRepositoryProtocol,
        *,
        execute_target: Callable[
            [dict[str, Any], dict[str, Any], dict[str, Any], TaskDefinition],
            Awaitable[Any],
        ],
        check_contention: (
            Callable[[dict[str, Any], TaskDefinition], bool] | None
        ) = None,
        on_wake: Callable[[], None] | None = None,
        max_concurrency: int = 4,
    ):
        self.repository = repository
        self._execute_target = execute_target
        self._check_contention = check_contention
        self._on_wake = on_wake
        self._limit = max(1, int(max_concurrency))
        self._global_slots = asyncio.Semaphore(self._limit)
        self._running_tasks: dict[str, asyncio.Task[Any]] = {}
        self._group_running: dict[str, set[str]] = {}
        self._schedule_running: dict[str, set[str]] = {}
        self._cancelled_groups: set[str] = set()

    @property
    def active_count(self) -> int:
        """Return the number of currently executing target worker tasks."""
        return len(self._running_tasks)

    @property
    def concurrency_limit(self) -> int:
        """Return the global concurrency cap."""
        return self._limit

    def set_concurrency_limit(self, limit: int) -> None:
        """Update the global concurrency semaphore when idle."""
        if self._running_tasks:
            raise RuntimeError(
                "Cannot change scheduler concurrency limit while target workers are active"
            )
        self._limit = max(1, int(limit))
        self._global_slots = asyncio.Semaphore(self._limit)

    def cancel_group(self, group_id: str) -> None:
        """Request cancellation of all in-process workers belonging to ``group_id``."""
        active_exec_ids = list(self._group_running.get(group_id, set()))
        if not active_exec_ids:
            return
        self._cancelled_groups.add(group_id)
        for exec_id in active_exec_ids:
            task = self._running_tasks.get(exec_id)
            if task is not None and not task.done():
                task.cancel()

    def is_schedule_active(self, schedule_id: str) -> bool:
        """Return whether ``schedule_id`` has any active in-process target workers."""
        return bool(self._schedule_running.get(schedule_id))

    def active_server_names(self) -> set[str]:
        """Return schedule IDs currently running."""
        return {sid for sid, ids in self._schedule_running.items() if ids}

    def next_wakeup_delay(
        self,
        active_groups: list[dict[str, Any]],
        now: datetime | None = None,
        *,
        schedule_configs: dict[str, dict[str, Any]] | None = None,
    ) -> float | None:
        """Compute seconds until the earliest dispatchable target becomes due."""
        moment = now or datetime.now(timezone.utc)
        earliest: float | None = None

        by_schedule: dict[str, list[dict[str, Any]]] = {}
        for group in active_groups:
            if group.get("status") == "paused":
                continue
            by_schedule.setdefault(group["schedule_id"], []).append(group)

        for schedule_id, groups in by_schedule.items():
            overlap_policy = "skip"
            if schedule_configs is not None:
                cfg = schedule_configs.get(schedule_id)
                if cfg is not None:
                    overlap_policy = (cfg.get("execution") or {}).get(
                        "overlap_policy", "skip"
                    )
            ordered = sorted(
                groups, key=lambda g: (g.get("created_at") or "", g["group_id"])
            )
            eligible_groups = (
                ordered[:1] if overlap_policy in ("queue", "skip") else ordered
            )

            for group in eligible_groups:
                group_id = group["group_id"]
                mode = group.get("execution_mode", "parallel")
                targets = sorted(
                    group.get("targets", []),
                    key=lambda t: int(t.get("sequence_index", 0)),
                )
                running_in_group = set(self._group_running.get(group_id, set()))
                for t in targets:
                    if t.get("status") == "running":
                        running_in_group.add(t["execution_id"])
                group_cap = (
                    1
                    if mode == "sequential"
                    else (
                        int(group["max_concurrency"])
                        if group.get("max_concurrency")
                        else self._limit
                    )
                )
                if len(running_in_group) >= group_cap:
                    continue

                for target in targets:
                    exec_id = target["execution_id"]
                    status = target.get("status")
                    if exec_id in self._running_tasks or status == "running":
                        if mode == "sequential":
                            break
                        continue
                    if status in ("completed", "skipped", "cancelled"):
                        continue
                    if status in ("failed", "interrupted") and not target.get(
                        "next_retry_at"
                    ):
                        continue

                    candidates: list[datetime] = []
                    nb = _parse_iso(target.get("not_before"))
                    if nb is not None and nb > moment:
                        candidates.append(nb)
                    nr = _parse_iso(target.get("next_retry_at"))
                    if nr is not None and nr > moment:
                        candidates.append(nr)

                    if candidates:
                        wait_s = max(0.0, (max(candidates) - moment).total_seconds())
                    elif status == "deferred":
                        wait_s = 5.0
                    else:
                        # If a target is already due right after dispatch_ready(), it was
                        # skipped due to contention or unavailable handler; back off briefly.
                        wait_s = 1.0 if schedule_configs is not None else 0.0

                    if earliest is None or wait_s < earliest:
                        earliest = wait_s
                    if mode == "sequential":
                        break
        return earliest

    async def dispatch_ready(
        self,
        active_groups: list[dict[str, Any]],
        schedule_configs: dict[str, dict[str, Any]],
        get_definition: Callable[[str], TaskDefinition | None],
        *,
        now: datetime | None = None,
    ) -> int:
        """Launch asyncio workers for all eligible targets in ``active_groups``."""
        moment = now or datetime.now(timezone.utc)
        dispatched = 0

        # Group active groups by schedule to enforce overlap_policy == "queue".
        by_schedule: dict[str, list[dict[str, Any]]] = {}
        for group in active_groups:
            if group.get("status") == "paused":
                continue
            by_schedule.setdefault(group["schedule_id"], []).append(group)

        for schedule_id, groups in by_schedule.items():
            config = schedule_configs.get(schedule_id)
            if config is None:
                continue
            execution_cfg = config.get("execution") or {}
            overlap_policy = execution_cfg.get("overlap_policy", "skip")

            # Ordered oldest-first by created_at
            ordered = sorted(
                groups, key=lambda g: (g.get("created_at") or "", g["group_id"])
            )
            eligible_groups = (
                ordered[:1] if overlap_policy in ("queue", "skip") else ordered
            )

            for group in eligible_groups:
                task_name = group.get("task_name") or config["task"]
                definition = get_definition(task_name)
                if definition is None:
                    continue
                dispatched += await self._dispatch_group(
                    group, config, definition, moment, clock_override=now
                )

        return dispatched

    async def _dispatch_group(
        self,
        group: dict[str, Any],
        config: dict[str, Any],
        definition: TaskDefinition,
        moment: datetime,
        *,
        clock_override: datetime | None = None,
    ) -> int:
        group_id = group["group_id"]
        if group.get("status") == "paused" or group_id in self._cancelled_groups:
            return 0
        mode = group.get("execution_mode", "parallel")
        targets = sorted(
            group.get("targets", []), key=lambda t: int(t.get("sequence_index", 0))
        )
        running_in_group = set(self._group_running.get(group_id, set()))
        for t in targets:
            if t.get("status") == "running":
                running_in_group.add(t["execution_id"])

        group_cap = (
            1
            if mode == "sequential"
            else (
                int(group["max_concurrency"])
                if group.get("max_concurrency")
                else self._limit
            )
        )
        available_slots = max(0, group_cap - len(running_in_group))
        if available_slots <= 0:
            return 0

        launched = 0
        for target in targets:
            if launched >= available_slots:
                break
            exec_id = target["execution_id"]
            if exec_id in self._running_tasks or exec_id in running_in_group:
                continue
            status = target.get("status")
            if status in ("completed", "skipped", "cancelled", "running"):
                continue
            if status in ("failed", "interrupted"):
                next_retry = _parse_iso(target.get("next_retry_at"))
                if next_retry is None:
                    continue
                if moment < next_retry:
                    if mode == "sequential":
                        break
                    continue
                created_at = _parse_iso(group.get("created_at"))
                if created_at is not None and moment - created_at >= _RETRY_WINDOW:
                    await self.repository.complete_target_execution(
                        exec_id,
                        lease=None,
                        status="failed",
                        finished_at=moment.isoformat(),
                        error="Automatic retry window expired; review before retrying.",
                        next_retry_at=None,
                        skip_remaining=not group.get("continue_on_failure", True),
                    )
                    if mode == "sequential" and not group.get(
                        "continue_on_failure", True
                    ):
                        break
                    continue
            not_before = _parse_iso(target.get("not_before"))
            if not_before is not None and moment < not_before:
                if mode == "sequential":
                    break
                continue

            if (
                definition.requires_server_lock
                and self._check_contention is not None
                and self._check_contention(target, definition)
            ):
                if mode == "sequential":
                    break
                continue

            task = asyncio.create_task(
                self._run_target(
                    group, target, config, definition, clock_override=clock_override
                ),
                name=f"scheduler:target:{group['schedule_id']}:{target['target_key']}",
            )
            self._running_tasks[exec_id] = task
            self._group_running.setdefault(group_id, set()).add(exec_id)
            self._schedule_running.setdefault(group["schedule_id"], set()).add(exec_id)

            def _make_done_cb(
                eid: str = exec_id, gid: str = group_id, sid: str = group["schedule_id"]
            ) -> Callable[[asyncio.Task[Any]], None]:
                def _done(done: asyncio.Task[Any]) -> None:
                    self._on_target_done(eid, gid, sid, done)

                return _done

            task.add_done_callback(_make_done_cb())
            launched += 1
            if mode == "sequential":
                break

        return launched

    def _on_target_done(
        self,
        execution_id: str,
        group_id: str,
        schedule_id: str,
        task: asyncio.Task[Any],
    ) -> None:
        if self._running_tasks.get(execution_id) is task:
            self._running_tasks.pop(execution_id, None)
        g_set = self._group_running.get(group_id)
        if g_set is not None:
            g_set.discard(execution_id)
            if not g_set:
                self._group_running.pop(group_id, None)
                self._cancelled_groups.discard(group_id)
        s_set = self._schedule_running.get(schedule_id)
        if s_set is not None:
            s_set.discard(execution_id)
            if not s_set:
                self._schedule_running.pop(schedule_id, None)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning(
                    "Scheduler target worker failed unexpectedly (%s): %s",
                    execution_id,
                    type(exc).__name__,
                )
        if self._on_wake is not None:
            self._on_wake()

    @staticmethod
    async def _await_shielded(coro: Any) -> Any:
        task = asyncio.ensure_future(coro)
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        try:
            return task.result()
        finally:
            if cancelled:
                raise asyncio.CancelledError

    async def _run_target(
        self,
        group: dict[str, Any],
        target: dict[str, Any],
        config: dict[str, Any],
        definition: TaskDefinition,
        *,
        clock_override: datetime | None = None,
    ) -> None:
        exec_id = target["execution_id"]
        group_id = group["group_id"]

        async with self._global_slots:
            if group_id in self._cancelled_groups:
                return
            lease = uuid4().hex
            now = clock_override or datetime.now(timezone.utc)
            claim_task = asyncio.create_task(
                self.repository.claim_target_execution(
                    exec_id,
                    lease=lease,
                    lease_expires_at=(
                        now + timedelta(seconds=LEASE_TTL_SECONDS)
                    ).isoformat(),
                    now_iso=now.isoformat(),
                    correlation_id=group.get("correlation_id"),
                )
            )
            try:
                claimed = await self._await_shielded(claim_task)
            except asyncio.CancelledError:
                claimed = (
                    claim_task.result()
                    if claim_task.done() and not claim_task.cancelled()
                    else None
                )
                if claimed is not None:
                    cancel_status = (
                        "cancelled"
                        if group_id in self._cancelled_groups
                        else "interrupted"
                    )
                    cancel_msg = (
                        "Execution group cancelled by administrator."
                        if cancel_status == "cancelled"
                        else "Task interrupted by shutdown."
                    )
                    try:
                        await self._await_shielded(
                            self.repository.complete_target_execution(
                                exec_id,
                                lease=lease,
                                status=cancel_status,
                                finished_at=datetime.now(timezone.utc).isoformat(),
                                error=cancel_msg,
                            )
                        )
                    except asyncio.CancelledError:
                        pass
                raise
            if claimed is None:
                return

            outcome = "completed"
            error_msg: str | None = None
            next_retry_at: str | None = None
            decrement_attempt = False
            skip_remaining = False
            next_target_not_before: str | None = None
            cancelled_exc: asyncio.CancelledError | None = None

            try:
                await self._execute_target(group, claimed, config, definition)
            except DeferredRun:
                outcome = "deferred"
                decrement_attempt = True
            except TargetNotFoundError as exc:
                outcome = "failed"
                error_msg = str(exc)
                skip_remaining = not bool(group.get("continue_on_failure", True))
            except asyncio.CancelledError as exc:
                if group_id in self._cancelled_groups:
                    outcome = "cancelled"
                    error_msg = "Execution group cancelled by administrator."
                else:
                    outcome = "interrupted"
                    error_msg = "Task interrupted by shutdown."
                cancelled_exc = exc
            except Exception as exc:
                log_operation_error(
                    logger,
                    "Scheduled target failed: schedule=%s group=%s target=%s",
                    group["schedule_id"],
                    group_id,
                    target["target_key"],
                    error=exc,
                )
                outcome = "failed"
                error_msg = (
                    str(exc)
                    if str(exc)
                    else "Scheduled task failed; inspect diagnostics and logs."
                )
                finished_now = clock_override or datetime.now(timezone.utc)
                attempts = int(claimed.get("attempts", 1))
                created_at = _parse_iso(group.get("created_at")) or finished_now
                can_retry = (
                    group.get("trigger_type") == "scheduled"
                    and attempts < _MAX_AUTO_ATTEMPTS
                    and (finished_now - created_at) < _RETRY_WINDOW
                )
                if can_retry:
                    retry_at = finished_now + timedelta(seconds=60 * (2**attempts))
                    if retry_at - created_at < _RETRY_WINDOW:
                        next_retry_at = retry_at.isoformat()
                if next_retry_at is None:
                    skip_remaining = not bool(group.get("continue_on_failure", True))
            finally:
                finished = clock_override or datetime.now(timezone.utc)
                if (
                    (
                        outcome == "completed"
                        or (outcome == "failed" and next_retry_at is None)
                    )
                    and not skip_remaining
                    and group.get("execution_mode") == "sequential"
                    and int(group.get("delay_seconds", 0) or 0) > 0
                ):
                    next_target_not_before = (
                        finished + timedelta(seconds=int(group["delay_seconds"]))
                    ).isoformat()

                try:
                    await self._await_shielded(
                        self.repository.complete_target_execution(
                            exec_id,
                            lease=lease,
                            status=outcome,
                            finished_at=finished.isoformat(),
                            error=error_msg,
                            next_retry_at=next_retry_at,
                            decrement_attempt=decrement_attempt,
                            next_target_not_before=next_target_not_before,
                            skip_remaining=skip_remaining,
                        )
                    )
                except asyncio.CancelledError as cancel_during_complete:
                    if cancelled_exc is None:
                        cancelled_exc = cancel_during_complete
            if cancelled_exc is not None:
                raise cancelled_exc

    async def shutdown(self) -> None:
        """Cancel and await all running target worker tasks."""
        tasks = list(self._running_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._running_tasks.clear()
        self._group_running.clear()
        self._schedule_running.clear()
        self._cancelled_groups.clear()
