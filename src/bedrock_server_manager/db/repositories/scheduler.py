"""Transactional scheduler definitions, execution groups, and per-target state."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, List

from sqlalchemy import delete, func, select

from ...error import UserInputError
from ..models import ExecutionGroup, Schedule, TargetExecution
from ..protocols import clear_lease, has_active_lease, schedule_activation

_MAX_RETAINED_GROUPS = 100
_TERMINAL_TARGET_STATUSES = frozenset({"completed", "skipped", "cancelled"})
_ACTIVE_GROUP_STATUSES = frozenset({"pending", "running", "paused"})
TERMINAL_GROUP_STATUSES = frozenset(
    {"completed", "failed", "cancelled", "skipped", "partial", "interrupted"}
)
_DISPATCHABLE_GROUP_STATUSES = frozenset({"pending", "running"})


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


def _target_to_dict(row: TargetExecution) -> dict[str, Any]:
    return {
        "execution_id": row.execution_id,
        "group_id": row.group_id,
        "schedule_id": row.schedule_id,
        "target_key": row.target_key,
        "target_payload": (
            dict(row.target_payload)
            if isinstance(row.target_payload, dict)
            else row.target_payload
        ),
        "sequence_index": row.sequence_index,
        "status": row.status,
        "attempts": row.attempts,
        "retry_count": row.retry_count,
        "lease": row.lease,
        "lease_expires_at": row.lease_expires_at,
        "not_before": row.not_before,
        "next_retry_at": row.next_retry_at,
        "idempotency_key": row.idempotency_key,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "correlation_id": row.correlation_id,
        "error": row.error,
    }


def _group_to_dict(
    row: ExecutionGroup, *, targets: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "group_id": row.group_id,
        "schedule_id": row.schedule_id,
        "slot": row.slot,
        "trigger_type": row.trigger_type,
        "status": row.status,
        "task_name": row.task_name,
        "options_snapshot": (
            dict(row.options_snapshot)
            if isinstance(row.options_snapshot, dict)
            else row.options_snapshot
        ),
        "config_revision": row.config_revision,
        "execution_mode": row.execution_mode,
        "delay_seconds": row.delay_seconds,
        "max_concurrency": row.max_concurrency,
        "continue_on_failure": row.continue_on_failure,
        "total_targets": row.total_targets,
        "completed_targets": row.completed_targets,
        "failed_targets": row.failed_targets,
        "skipped_targets": row.skipped_targets,
        "created_at": row.created_at,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "correlation_id": row.correlation_id,
        "error": row.error,
    }
    if targets is not None:
        data["targets"] = targets
    return data


def _compute_group_rollup(
    group: ExecutionGroup,
    targets: list[TargetExecution],
    *,
    now_iso: str,
) -> bool:
    """Recompute aggregate target counts and status on ``group``.

    Returns ``True`` when the group has transitioned into a terminal status.
    """
    total = len(targets)
    completed = sum(1 for t in targets if t.status == "completed")
    skipped = sum(1 for t in targets if t.status in ("skipped", "cancelled"))
    failed = sum(1 for t in targets if t.status in ("failed", "interrupted"))
    running = sum(1 for t in targets if t.status == "running")
    pending_or_deferred = sum(1 for t in targets if t.status in ("pending", "deferred"))
    retriable = sum(
        1
        for t in targets
        if t.status in ("failed", "interrupted") and t.next_retry_at is not None
    )

    group.total_targets = total
    group.completed_targets = completed
    group.failed_targets = failed
    group.skipped_targets = skipped

    if total == 0:
        group.status = "completed"
        group.finished_at = group.finished_at or now_iso
        return True

    if running > 0:
        if group.status != "paused":
            group.status = "running"
        group.finished_at = None
        return False

    if pending_or_deferred > 0 or retriable > 0:
        if group.status != "paused":
            group.status = "running" if group.started_at is not None else "pending"
        group.finished_at = None
        return False

    # All targets are terminal (no pending, deferred, running, or scheduled retries)
    group.finished_at = now_iso
    cancelled = sum(1 for t in targets if t.status == "cancelled")
    if completed == total:
        group.status = "completed"
        group.error = None
    elif cancelled > 0 and failed == 0:
        group.status = "cancelled"
        group.error = group.error or "Execution group cancelled."
    elif skipped == total:
        group.status = "skipped"
    elif completed > 0:
        group.status = "partial"
        first_err = next((t.error for t in targets if t.error), None)
        group.error = first_err or f"{failed} of {total} target(s) failed."
    elif any(t.status == "interrupted" for t in targets) and not any(
        t.status == "failed" for t in targets
    ):
        group.status = "interrupted"
        first_err = next((t.error for t in targets if t.error), None)
        group.error = first_err or "Scheduled execution interrupted."
    else:
        group.status = "failed"
        first_err = next((t.error for t in targets if t.error), None)
        group.error = first_err or f"{failed} of {total} target(s) failed."
    return True


class SchedulerRepository:
    """Persistent repository for schedules, execution groups, and target executions."""

    def __init__(self, db, *, storage=None):
        self.db = db
        self.storage = storage

    @asynccontextmanager
    async def _write(self, names=()):
        if self.storage is None:
            async with self.db.session_manager() as session:
                try:
                    yield session
                    await session.commit()
                except BaseException:
                    await session.rollback()
                    raise
            return
        storage = self.storage
        async with storage._write_scope():
            async with storage.transaction() as session:
                yield session
                await session.flush()
                query = select(Schedule)
                if names:
                    query = query.where(Schedule.schedule_id.in_(names))
                rows = self._rows((await session.execute(query)).scalars().all())
            state = storage._scheduler_state
            if state is not None:
                if names:
                    state.scheduler.update_loaded(names, rows)
                else:
                    state.scheduler.replace_loaded(rows)

    @staticmethod
    def _rows(rows):
        return [(r.schedule_id, dict(r.configuration), dict(r.state)) for r in rows]

    async def list(self) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
        async with self.db.session_manager() as session:
            rows = (
                (await session.execute(select(Schedule).order_by(Schedule.schedule_id)))
                .scalars()
                .all()
            )
            return [(r.schedule_id, dict(r.configuration), dict(r.state)) for r in rows]

    async def save(
        self,
        name: str,
        config: dict[str, Any],
        *,
        initial_state: dict[str, Any] | None = None,
    ) -> None:
        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            if row is None:
                session.add(
                    Schedule(
                        schedule_id=name,
                        configuration=config,
                        state=initial_state or self._activation(config),
                    )
                )
            elif row.configuration != config:
                row.configuration = config
                previous_state = dict(row.state)
                row.state = self._activation(config)
                if previous_state.get("last_success_at"):
                    row.state["last_success_at"] = previous_state["last_success_at"]
                if has_active_lease(previous_state):
                    preserved = {"lease": previous_state["lease"]}
                    if previous_state.get("lease_expires_at"):
                        preserved["lease_expires_at"] = previous_state[
                            "lease_expires_at"
                        ]
                    row.state = dict(row.state, **preserved)

    @staticmethod
    def _activation(config: dict[str, Any]) -> dict[str, Any]:
        return schedule_activation(config)

    async def mutate(self, name: str, callback) -> Any:
        """Serialize cursor transitions with configuration changes and deletion."""
        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            if row is None:
                return None
            state = dict(row.state)
            result = callback(dict(row.configuration), state)
            row.state = state
            return result

    async def completed(self, name: str, slot: str) -> bool:
        async with self.db.session_manager() as session:
            row = await session.scalar(
                select(ExecutionGroup.group_id)
                .where(
                    ExecutionGroup.schedule_id == name,
                    ExecutionGroup.slot == slot,
                    ExecutionGroup.status == "completed",
                )
                .limit(1)
            )
            return row is not None

    async def delete(self, name: str) -> None:
        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            active_group = await session.scalar(
                select(ExecutionGroup.group_id)
                .where(
                    ExecutionGroup.schedule_id == name,
                    ExecutionGroup.status.in_(tuple(_ACTIVE_GROUP_STATUSES)),
                )
                .limit(1)
            )
            if active_group is not None or (
                row is not None
                and (
                    has_active_lease(row.state)
                    or (
                        row.state.get("status") == "running"
                        and not row.state.get("lease")
                    )
                )
            ):
                raise UserInputError(
                    "Wait for the active schedule run to finish before removing it"
                )
            await session.execute(
                delete(TargetExecution).where(TargetExecution.schedule_id == name)
            )
            await session.execute(
                delete(ExecutionGroup).where(ExecutionGroup.schedule_id == name)
            )
            await session.execute(delete(Schedule).where(Schedule.schedule_id == name))

    async def state(self, name: str, value: dict[str, Any] | None = None) -> Any:
        if value is None:
            async with self.db.session_manager() as session:
                row = await session.get(Schedule, name)
                if row is None:
                    raise RuntimeError("Schedule was removed")
                return dict(row.state)
        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            if row is None:
                raise RuntimeError("Schedule was removed")
            row.state = dict(value)

    async def create_execution_group(
        self,
        schedule_id: str,
        *,
        group_id: str,
        slot: str,
        trigger_type: str,
        execution_mode: str,
        delay_seconds: int,
        max_concurrency: int | None,
        continue_on_failure: bool,
        targets: List[dict[str, Any]],
        status: str = "pending",
        task_name: str | None = None,
        options_snapshot: dict[str, Any] | None = None,
        config_revision: str | None = None,
        correlation_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._write((schedule_id,)) as session:
            group = ExecutionGroup(
                group_id=group_id,
                schedule_id=schedule_id,
                slot=slot,
                trigger_type=trigger_type,
                status=status,
                task_name=task_name,
                options_snapshot=(
                    dict(options_snapshot)
                    if isinstance(options_snapshot, dict)
                    else options_snapshot
                ),
                config_revision=config_revision,
                execution_mode=execution_mode,
                delay_seconds=delay_seconds,
                max_concurrency=max_concurrency,
                continue_on_failure=continue_on_failure,
                total_targets=len(targets),
                completed_targets=0,
                failed_targets=0,
                skipped_targets=0,
                created_at=now_iso,
                started_at=now_iso if status == "running" else None,
                finished_at=now_iso if status not in _ACTIVE_GROUP_STATUSES else None,
                correlation_id=correlation_id,
                error=error,
            )
            session.add(group)
            target_rows: list[TargetExecution] = []
            for item in targets:
                t_row = TargetExecution(
                    execution_id=item["execution_id"],
                    group_id=group_id,
                    schedule_id=schedule_id,
                    target_key=item["target_key"],
                    target_payload=item.get("target_payload"),
                    sequence_index=item.get("sequence_index", 0),
                    status=item.get("status", "pending"),
                    attempts=item.get("attempts", 0),
                    retry_count=item.get("retry_count", 0),
                    lease=item.get("lease"),
                    lease_expires_at=item.get("lease_expires_at"),
                    not_before=item.get("not_before"),
                    next_retry_at=item.get("next_retry_at"),
                    idempotency_key=item["idempotency_key"],
                    started_at=item.get("started_at"),
                    finished_at=item.get("finished_at"),
                    correlation_id=item.get("correlation_id") or correlation_id,
                    error=item.get("error"),
                )
                session.add(t_row)
                target_rows.append(t_row)

            if target_rows and status in _ACTIVE_GROUP_STATUSES:
                _compute_group_rollup(group, target_rows, now_iso=now_iso)

            await session.flush()

            # Retain only the latest _MAX_RETAINED_GROUPS per schedule (never pruning active groups).
            stale_ids = (
                (
                    await session.execute(
                        select(ExecutionGroup.group_id)
                        .where(
                            ExecutionGroup.schedule_id == schedule_id,
                            ExecutionGroup.status.notin_(tuple(_ACTIVE_GROUP_STATUSES)),
                        )
                        .order_by(
                            ExecutionGroup.created_at.desc(),
                            ExecutionGroup.group_id.desc(),
                        )
                        .offset(_MAX_RETAINED_GROUPS)
                    )
                )
                .scalars()
                .all()
            )
            if stale_ids:
                await session.execute(
                    delete(TargetExecution).where(
                        TargetExecution.group_id.in_(stale_ids)
                    )
                )
                await session.execute(
                    delete(ExecutionGroup).where(ExecutionGroup.group_id.in_(stale_ids))
                )

            return _group_to_dict(
                group, targets=[_target_to_dict(t) for t in target_rows]
            )

    async def plan_scheduled_execution_group(
        self,
        schedule_id: str,
        *,
        group_id: str,
        slot: str,
        trigger_type: str,
        execution_mode: str,
        delay_seconds: int,
        max_concurrency: int | None,
        continue_on_failure: bool,
        targets: List[dict[str, Any]],
        status: str = "pending",
        task_name: str | None = None,
        options_snapshot: dict[str, Any] | None = None,
        config_revision: str | None = None,
        correlation_id: str | None = None,
        error: str | None = None,
        evaluated_at: str | None = None,
        config_matcher: Callable[[dict[str, Any]], bool] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically persist a scheduled execution group and advance the schedule cursor.

        Idempotently returns ``(existing_group, False)`` if a scheduled execution
        group already exists for ``(schedule_id, slot)``, reconciling the
        schedule's ``last_planned_slot`` in the same transaction.
        """
        now_iso = evaluated_at or datetime.now(timezone.utc).isoformat()
        async with self._write((schedule_id,)) as session:
            existing = (
                await session.execute(
                    select(ExecutionGroup)
                    .where(
                        ExecutionGroup.schedule_id == schedule_id,
                        ExecutionGroup.slot == slot,
                        ExecutionGroup.trigger_type == "scheduled",
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()

            if existing is not None:
                sched = await session.get(Schedule, schedule_id)
                if sched is not None:
                    st = dict(sched.state)
                    prev_slot = st.get("last_planned_slot")
                    if not prev_slot or str(prev_slot) < slot:
                        st["last_planned_slot"] = slot
                        st["slot"] = slot
                        st["last_evaluated_at"] = now_iso
                        st["active_group_id"] = existing.group_id
                        sched.state = st
                existing_targets = (
                    (
                        await session.execute(
                            select(TargetExecution)
                            .where(TargetExecution.group_id == existing.group_id)
                            .order_by(TargetExecution.sequence_index.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                return (
                    _group_to_dict(
                        existing,
                        targets=[_target_to_dict(t) for t in existing_targets],
                    ),
                    False,
                )

            group = ExecutionGroup(
                group_id=group_id,
                schedule_id=schedule_id,
                slot=slot,
                trigger_type=trigger_type,
                status=status,
                task_name=task_name,
                options_snapshot=(
                    dict(options_snapshot)
                    if isinstance(options_snapshot, dict)
                    else options_snapshot
                ),
                config_revision=config_revision,
                execution_mode=execution_mode,
                delay_seconds=delay_seconds,
                max_concurrency=max_concurrency,
                continue_on_failure=continue_on_failure,
                total_targets=len(targets),
                completed_targets=0,
                failed_targets=0,
                skipped_targets=0,
                created_at=now_iso,
                started_at=now_iso if status == "running" else None,
                finished_at=now_iso if status not in _ACTIVE_GROUP_STATUSES else None,
                correlation_id=correlation_id,
                error=error,
            )
            session.add(group)
            target_rows: list[TargetExecution] = []
            for item in targets:
                t_row = TargetExecution(
                    execution_id=item["execution_id"],
                    group_id=group_id,
                    schedule_id=schedule_id,
                    target_key=item["target_key"],
                    target_payload=item.get("target_payload"),
                    sequence_index=item.get("sequence_index", 0),
                    status=item.get("status", "pending"),
                    attempts=item.get("attempts", 0),
                    retry_count=item.get("retry_count", 0),
                    lease=item.get("lease"),
                    lease_expires_at=item.get("lease_expires_at"),
                    not_before=item.get("not_before"),
                    next_retry_at=item.get("next_retry_at"),
                    idempotency_key=item["idempotency_key"],
                    started_at=item.get("started_at"),
                    finished_at=item.get("finished_at"),
                    correlation_id=item.get("correlation_id") or correlation_id,
                    error=item.get("error"),
                )
                session.add(t_row)
                target_rows.append(t_row)

            if target_rows and status in _ACTIVE_GROUP_STATUSES:
                _compute_group_rollup(group, target_rows, now_iso=now_iso)

            sched = await session.get(Schedule, schedule_id)
            if sched is not None:
                if config_matcher is None or config_matcher(dict(sched.configuration)):
                    st = dict(sched.state)
                    st.update(
                        slot=slot,
                        last_planned_slot=slot,
                        last_evaluated_at=now_iso,
                        blocked_reason=None,
                        error=None,
                        active_group_id=group_id,
                    )
                    sched.state = st

            await session.flush()

            stale_ids = (
                (
                    await session.execute(
                        select(ExecutionGroup.group_id)
                        .where(
                            ExecutionGroup.schedule_id == schedule_id,
                            ExecutionGroup.status.notin_(tuple(_ACTIVE_GROUP_STATUSES)),
                        )
                        .order_by(
                            ExecutionGroup.created_at.desc(),
                            ExecutionGroup.group_id.desc(),
                        )
                        .offset(_MAX_RETAINED_GROUPS)
                    )
                )
                .scalars()
                .all()
            )
            if stale_ids:
                await session.execute(
                    delete(TargetExecution).where(
                        TargetExecution.group_id.in_(stale_ids)
                    )
                )
                await session.execute(
                    delete(ExecutionGroup).where(ExecutionGroup.group_id.in_(stale_ids))
                )

            return (
                _group_to_dict(
                    group, targets=[_target_to_dict(t) for t in target_rows]
                ),
                True,
            )

    async def prune_terminal_groups(
        self,
        *,
        cutoff_iso: str,
        dry_run: bool = False,
    ) -> tuple[int, int]:
        """Count or delete terminal execution groups finished before ``cutoff_iso``.

        Runs inside the repository's coordinated write lock so concurrent
        retries cannot race with history deletion.

        :returns: ``(groups_count, targets_count)``.
        """
        async with self._write() as session:
            group_cond = (
                ExecutionGroup.finished_at.is_not(None)
                & (ExecutionGroup.finished_at < cutoff_iso)
                & ExecutionGroup.status.in_(tuple(TERMINAL_GROUP_STATUSES))
            )
            group_ids = list(
                (
                    await session.scalars(
                        select(ExecutionGroup.group_id).where(group_cond)
                    )
                ).all()
            )
            if not group_ids:
                return 0, 0
            target_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(TargetExecution)
                        .where(TargetExecution.group_id.in_(group_ids))
                    )
                )
                or 0
            )
            if not dry_run:
                await session.execute(
                    delete(TargetExecution).where(
                        TargetExecution.group_id.in_(group_ids)
                    )
                )
                await session.execute(
                    delete(ExecutionGroup).where(ExecutionGroup.group_id.in_(group_ids))
                )
            return len(group_ids), target_count

    async def get_execution_group(self, group_id: str) -> dict[str, Any] | None:
        async with self.db.session_manager() as session:
            group = await session.get(ExecutionGroup, group_id)
            if group is None:
                return None
            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            return _group_to_dict(group, targets=[_target_to_dict(t) for t in targets])

    async def list_execution_groups(
        self,
        schedule_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> List[dict[str, Any]]:
        async with self.db.session_manager() as session:
            rows = (
                (
                    await session.execute(
                        select(ExecutionGroup)
                        .where(ExecutionGroup.schedule_id == schedule_id)
                        .order_by(
                            ExecutionGroup.created_at.desc(),
                            ExecutionGroup.group_id.desc(),
                        )
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [_group_to_dict(row) for row in rows]

    async def recent_execution_groups(
        self,
        names: Any,
        *,
        limit: int = 10,
    ) -> dict[str, List[dict[str, Any]]]:
        """Fetch bounded group histories across schedules in a single query."""
        schedule_ids = list(names)
        if not schedule_ids:
            return {}
        ranked = (
            select(
                ExecutionGroup,
                func.row_number()
                .over(
                    partition_by=ExecutionGroup.schedule_id,
                    order_by=(
                        ExecutionGroup.created_at.desc(),
                        ExecutionGroup.group_id.desc(),
                    ),
                )
                .label("position"),
            )
            .where(ExecutionGroup.schedule_id.in_(schedule_ids))
            .subquery()
        )
        async with self.db.session_manager() as session:
            rows = (
                (
                    await session.execute(
                        select(ranked)
                        .where(ranked.c.position <= limit)
                        .order_by(ranked.c.schedule_id, ranked.c.position)
                    )
                )
                .mappings()
                .all()
            )
        result: dict[str, list[dict[str, Any]]] = {name: [] for name in schedule_ids}
        fields = (
            "group_id",
            "schedule_id",
            "slot",
            "trigger_type",
            "status",
            "task_name",
            "config_revision",
            "execution_mode",
            "delay_seconds",
            "max_concurrency",
            "continue_on_failure",
            "total_targets",
            "completed_targets",
            "failed_targets",
            "skipped_targets",
            "created_at",
            "started_at",
            "finished_at",
            "correlation_id",
            "error",
        )
        for row in rows:
            result[row["schedule_id"]].append({k: row[k] for k in fields})
        return result

    async def list_active_groups(self) -> List[dict[str, Any]]:
        async with self.db.session_manager() as session:
            groups = (
                (
                    await session.execute(
                        select(ExecutionGroup)
                        .where(ExecutionGroup.status.in_(tuple(_ACTIVE_GROUP_STATUSES)))
                        .order_by(
                            ExecutionGroup.created_at.asc(),
                            ExecutionGroup.group_id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not groups:
                return []
            group_ids = [g.group_id for g in groups]
            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id.in_(group_ids))
                        .order_by(
                            TargetExecution.group_id.asc(),
                            TargetExecution.sequence_index.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_group: dict[str, list[dict[str, Any]]] = {gid: [] for gid in group_ids}
            for t in targets:
                by_group[t.group_id].append(_target_to_dict(t))
            return [_group_to_dict(g, targets=by_group[g.group_id]) for g in groups]

    async def has_active_group(
        self,
        schedule_id: str,
        *,
        exclude_group_id: str | None = None,
    ) -> bool:
        async with self.db.session_manager() as session:
            query = select(ExecutionGroup.group_id).where(
                ExecutionGroup.schedule_id == schedule_id,
                ExecutionGroup.status.in_(tuple(_ACTIVE_GROUP_STATUSES)),
            )
            if exclude_group_id is not None:
                query = query.where(ExecutionGroup.group_id != exclude_group_id)
            return (await session.scalar(query.limit(1))) is not None

    async def count_pending_groups(self, schedule_id: str) -> int:
        async with self.db.session_manager() as session:
            count = await session.scalar(
                select(func.count(ExecutionGroup.group_id)).where(
                    ExecutionGroup.schedule_id == schedule_id,
                    ExecutionGroup.status == "pending",
                )
            )
            return int(count or 0)

    async def claim_target_execution(
        self,
        execution_id: str,
        *,
        lease: str,
        lease_expires_at: str,
        now_iso: str,
        correlation_id: str | None = None,
    ) -> dict[str, Any] | None:
        now_dt = _parse_iso(now_iso) or datetime.now(timezone.utc)
        async with self._write() as session:
            target = await session.get(TargetExecution, execution_id)
            if target is None:
                return None
            if target.status not in ("pending", "deferred", "failed", "interrupted"):
                return None
            if target.lease and has_active_lease(
                {"lease": target.lease, "lease_expires_at": target.lease_expires_at},
                now_dt,
            ):
                return None
            not_before = _parse_iso(target.not_before)
            if not_before is not None and now_dt < not_before:
                return None
            next_retry = _parse_iso(target.next_retry_at)
            if next_retry is not None and now_dt < next_retry:
                return None

            group = await session.get(ExecutionGroup, target.group_id)
            if group is None or group.status not in _DISPATCHABLE_GROUP_STATUSES:
                return None

            target.status = "running"
            target.attempts = int(target.attempts or 0) + 1
            target.lease = lease
            target.lease_expires_at = lease_expires_at
            target.next_retry_at = None
            target.started_at = target.started_at or now_iso
            target.finished_at = None
            target.error = None
            if correlation_id:
                target.correlation_id = correlation_id

            if group.status == "pending":
                group.status = "running"
            if group.started_at is None:
                group.started_at = now_iso

            sched = await session.get(Schedule, target.schedule_id)
            if sched is not None:
                st = dict(sched.state)
                st["status"] = "running"
                st["slot"] = group.slot
                st["active_group_id"] = group.group_id
                sched.state = st

            return _target_to_dict(target)

    async def complete_target_execution(
        self,
        execution_id: str,
        *,
        lease: str | None,
        status: str,
        finished_at: str,
        error: str | None = None,
        next_retry_at: str | None = None,
        decrement_attempt: bool = False,
        next_target_not_before: str | None = None,
        skip_remaining: bool = False,
    ) -> dict[str, Any] | None:
        async with self._write() as session:
            target = await session.get(TargetExecution, execution_id)
            if target is None:
                return None
            if lease is not None and target.lease != lease:
                return None

            target.lease = None
            target.lease_expires_at = None
            target.status = status
            target.error = error[:500] if error else None
            target.next_retry_at = next_retry_at
            if decrement_attempt:
                target.attempts = max(0, int(target.attempts or 0) - 1)
            if status != "running":
                target.finished_at = finished_at

            group = await session.get(ExecutionGroup, target.group_id)
            if group is None:
                return None

            all_targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group.group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )

            if skip_remaining:
                for sibling in all_targets:
                    if sibling.execution_id == target.execution_id:
                        continue
                    if sibling.status == "pending" and not sibling.lease:
                        sibling.status = "skipped"
                        sibling.finished_at = finished_at
                        sibling.error = "Skipped after previous target failed (continue_on_failure=false)."
            elif next_target_not_before is not None:
                for sibling in all_targets:
                    if (
                        sibling.sequence_index > target.sequence_index
                        and sibling.status == "pending"
                    ):
                        sibling.not_before = next_target_not_before
                        break

            is_terminal = _compute_group_rollup(group, all_targets, now_iso=finished_at)

            sched = await session.get(Schedule, group.schedule_id)
            if sched is not None and is_terminal:
                st = dict(sched.state)
                clear_lease(st)
                if not sched.configuration.get("enabled", True):
                    st["status"] = "disabled"
                else:
                    st["status"] = group.status
                st["error"] = group.error
                st["last_group_id"] = group.group_id
                if st.get("active_group_id") == group.group_id:
                    st.pop("active_group_id", None)
                if group.status == "completed":
                    st["last_success_at"] = finished_at
                    completed_slots = list(st.get("completed_slots", []))
                    if group.slot not in completed_slots:
                        completed_slots.append(group.slot)
                    st["completed_slots"] = completed_slots[-32:]
                    if sched.configuration.get("schedule_kind") == "once":
                        cfg = dict(sched.configuration)
                        cfg["enabled"] = False
                        sched.configuration = cfg
                        st["status"] = "completed"
                elif group.status in ("partial", "failed", "interrupted"):
                    st["attempts"] = max(
                        (int(t.attempts or 0) for t in all_targets), default=1
                    )
                sched.state = st

            return _group_to_dict(
                group, targets=[_target_to_dict(t) for t in all_targets]
            )

    async def reconcile_target_execution(
        self,
        execution_id: str,
        *,
        finished_at: str,
    ) -> dict[str, Any] | None:
        return await self.complete_target_execution(
            execution_id,
            lease=None,
            status="completed",
            finished_at=finished_at,
            error=None,
            next_retry_at=None,
        )

    async def retry_execution_group(self, group_id: str) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        now_dt = datetime.now(timezone.utc)
        async with self._write() as session:
            group = await session.get(ExecutionGroup, group_id)
            if group is None:
                raise UserInputError(f"Execution group '{group_id}' does not exist")

            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            if any(
                t.status == "running"
                or has_active_lease(
                    {"lease": t.lease, "lease_expires_at": t.lease_expires_at}, now_dt
                )
                for t in targets
            ):
                raise UserInputError(
                    "Wait for active targets in this execution group to finish before retrying"
                )

            retryable = [
                t
                for t in targets
                if t.status
                in ("failed", "interrupted", "skipped", "deferred", "cancelled")
            ]
            if not retryable:
                raise UserInputError(
                    "No failed, interrupted, skipped, or cancelled targets are available to retry"
                )

            for t in retryable:
                t.status = "pending"
                t.retry_count = int(t.retry_count or 0) + 1
                t.attempts = 0
                t.lease = None
                t.lease_expires_at = None
                t.not_before = None
                t.next_retry_at = None
                t.finished_at = None
                t.error = None

            group.status = "pending"
            group.finished_at = None
            group.error = None
            _compute_group_rollup(group, targets, now_iso=now_iso)

            sched = await session.get(Schedule, group.schedule_id)
            if sched is not None:
                st = dict(sched.state)
                st["status"] = "pending"
                st["error"] = None
                st["blocked_reason"] = None
                st["active_group_id"] = group.group_id
                sched.state = st

            return _group_to_dict(group, targets=[_target_to_dict(t) for t in targets])

    async def pause_execution_group(self, group_id: str) -> dict[str, Any]:
        async with self._write() as session:
            group = await session.get(ExecutionGroup, group_id)
            if group is None:
                raise UserInputError(f"Execution group '{group_id}' does not exist")
            if group.status == "paused":
                targets = (
                    (
                        await session.execute(
                            select(TargetExecution)
                            .where(TargetExecution.group_id == group_id)
                            .order_by(TargetExecution.sequence_index.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                return _group_to_dict(
                    group, targets=[_target_to_dict(t) for t in targets]
                )
            if group.status not in _DISPATCHABLE_GROUP_STATUSES:
                raise UserInputError(
                    f"Cannot pause execution group in '{group.status}' state"
                )
            group.status = "paused"
            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            return _group_to_dict(group, targets=[_target_to_dict(t) for t in targets])

    async def resume_execution_group(self, group_id: str) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._write() as session:
            group = await session.get(ExecutionGroup, group_id)
            if group is None:
                raise UserInputError(f"Execution group '{group_id}' does not exist")
            if group.status != "paused":
                raise UserInputError(
                    f"Cannot resume execution group in '{group.status}' state"
                )
            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            group.status = "pending"
            _compute_group_rollup(group, targets, now_iso=now_iso)
            return _group_to_dict(group, targets=[_target_to_dict(t) for t in targets])

    async def cancel_execution_group(self, group_id: str) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._write() as session:
            group = await session.get(ExecutionGroup, group_id)
            if group is None:
                raise UserInputError(f"Execution group '{group_id}' does not exist")
            if group.status not in _ACTIVE_GROUP_STATUSES:
                raise UserInputError(
                    f"Cannot cancel execution group in '{group.status}' state"
                )
            targets = (
                (
                    await session.execute(
                        select(TargetExecution)
                        .where(TargetExecution.group_id == group_id)
                        .order_by(TargetExecution.sequence_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            for t in targets:
                if t.status in ("pending", "deferred"):
                    t.status = "cancelled"
                    t.finished_at = now_iso
                    t.next_retry_at = None
                    t.error = "Cancelled by administrator."
                elif t.status in ("failed", "interrupted") and t.next_retry_at:
                    t.next_retry_at = None
            group.status = "running"
            _compute_group_rollup(group, targets, now_iso=now_iso)
            return _group_to_dict(group, targets=[_target_to_dict(t) for t in targets])

    async def recover(self) -> List[dict[str, Any]]:
        """Mark interrupted target executions on startup while keeping pending/completed intact."""
        now_iso = datetime.now(timezone.utc).isoformat()
        interrupted_targets: list[dict[str, Any]] = []
        async with self._write() as session:
            running_targets = (
                (
                    await session.execute(
                        select(TargetExecution).where(
                            (TargetExecution.status == "running")
                            | (TargetExecution.lease.is_not(None))
                        )
                    )
                )
                .scalars()
                .all()
            )
            affected_group_ids: set[str] = set()
            for target in running_targets:
                was_running = target.status == "running"
                target.lease = None
                target.lease_expires_at = None
                if was_running:
                    target.status = "interrupted"
                    target.finished_at = now_iso
                    target.error = "Application stopped before the task completed."
                    target.next_retry_at = now_iso
                    interrupted_targets.append(_target_to_dict(target))
                affected_group_ids.add(target.group_id)

            active_groups = (
                (
                    await session.execute(
                        select(ExecutionGroup).where(
                            ExecutionGroup.status.in_(tuple(_ACTIVE_GROUP_STATUSES))
                        )
                    )
                )
                .scalars()
                .all()
            )
            for group in active_groups:
                affected_group_ids.add(group.group_id)

            for gid in affected_group_ids:
                group = await session.get(ExecutionGroup, gid)
                if group is None:
                    continue
                targets = (
                    (
                        await session.execute(
                            select(TargetExecution)
                            .where(TargetExecution.group_id == gid)
                            .order_by(TargetExecution.sequence_index.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                has_work = any(
                    t.status in ("pending", "deferred", "interrupted") for t in targets
                )
                if has_work:
                    if group.status != "paused":
                        group.status = "pending"
                    group.finished_at = None
                    _compute_group_rollup(group, targets, now_iso=now_iso)
                    if group.status == "running":
                        group.status = "pending"
                else:
                    _compute_group_rollup(group, targets, now_iso=now_iso)

            schedules = (await session.execute(select(Schedule))).scalars().all()
            # Reconcile each schedule's last_planned_slot against persisted scheduled groups
            latest_slots: dict[str, tuple[str, str]] = {}
            scheduled_groups = (
                await session.execute(
                    select(
                        ExecutionGroup.schedule_id,
                        ExecutionGroup.slot,
                        ExecutionGroup.group_id,
                    ).where(ExecutionGroup.trigger_type == "scheduled")
                )
            ).all()
            for s_id, s_slot, s_gid in scheduled_groups:
                if not s_slot:
                    continue
                prev = latest_slots.get(s_id)
                if prev is None or str(s_slot) > prev[0]:
                    latest_slots[s_id] = (str(s_slot), str(s_gid))

            for row in schedules:
                value = dict(row.state)
                changed = False
                if value.get("status") == "running" or value.get("lease"):
                    clear_lease(value)
                    value.update(
                        status="interrupted",
                        error="Application stopped before the task completed.",
                    )
                    changed = True
                latest = latest_slots.get(row.schedule_id)
                if latest is not None:
                    persisted_slot, persisted_gid = latest
                    current_planned = value.get("last_planned_slot")
                    if not current_planned or str(current_planned) < persisted_slot:
                        value["last_planned_slot"] = persisted_slot
                        value["slot"] = persisted_slot
                        value.setdefault("active_group_id", persisted_gid)
                        changed = True
                if changed:
                    row.state = value

        return interrupted_targets
