"""Transactional scheduler definitions, cursors, and bounded attempt history."""

from contextlib import asynccontextmanager

from sqlalchemy import delete, select

from ..models import Schedule, ScheduleRun


class SchedulerRepository:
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
            # The read model becomes visible only after the transaction commits.
            state = storage._scheduler_state
            if state is not None:
                if names:
                    state.scheduler.update_loaded(names, rows)
                else:
                    state.scheduler.replace_loaded(rows)

    @staticmethod
    def _rows(rows):
        return [(r.schedule_id, dict(r.configuration), dict(r.state)) for r in rows]

    async def list(self):
        async with self.db.session_manager() as session:
            rows = (
                (await session.execute(select(Schedule).order_by(Schedule.schedule_id)))
                .scalars()
                .all()
            )
            return [(r.schedule_id, dict(r.configuration), dict(r.state)) for r in rows]

    async def save(self, name, config, *, initial_state=None):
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
                from ...scheduler.runner import has_active_lease

                row.configuration = config
                previous_state = dict(row.state)
                row.state = self._activation(config)
                if has_active_lease(previous_state):
                    preserved = {"lease": previous_state["lease"]}
                    if previous_state.get("lease_expires_at"):
                        preserved["lease_expires_at"] = previous_state[
                            "lease_expires_at"
                        ]
                    row.state = dict(row.state, **preserved)

    @staticmethod
    def _activation(config):
        from ...scheduler.runner import activation

        return activation(config)

    async def mutate(self, name, callback):
        """Serialize cursor transitions with configuration changes and deletion."""
        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            if row is None:
                return None
            state = dict(row.state)
            result = callback(dict(row.configuration), state)
            row.state = state
            return result

    async def completed(self, name, slot):
        async with self.db.session_manager() as session:
            row = await session.scalar(
                select(ScheduleRun.run_id)
                .where(
                    ScheduleRun.schedule_id == name,
                    ScheduleRun.slot == slot,
                    ScheduleRun.status == "completed",
                )
                .limit(1)
            )
            return row is not None

    async def histories(self, names, limit=20):
        """Fetch bounded histories in one query, including on SQLite and MySQL."""
        from sqlalchemy import func

        names = list(names)
        if not names:
            return {}
        ranked = (
            select(
                ScheduleRun,
                func.row_number()
                .over(
                    partition_by=ScheduleRun.schedule_id,
                    order_by=(ScheduleRun.started_at.desc(), ScheduleRun.run_id.desc()),
                )
                .label("position"),
            )
            .where(ScheduleRun.schedule_id.in_(names))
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
        result = {name: [] for name in names}
        for row in rows:
            result[row["schedule_id"]].append(
                {
                    k: row[k]
                    for k in (
                        "run_id",
                        "schedule_id",
                        "slot",
                        "status",
                        "started_at",
                        "finished_at",
                        "correlation_id",
                        "error",
                    )
                }
            )
        return result

    async def delete(self, name):
        from ...scheduler.runner import has_active_lease

        async with self._write((name,)) as session:
            row = await session.get(Schedule, name)
            if row is not None and (
                has_active_lease(row.state)
                or (row.state.get("status") == "running" and not row.state.get("lease"))
            ):
                from ...error import UserInputError

                raise UserInputError(
                    "Wait for the active schedule run to finish before removing it"
                )
            await session.execute(delete(Schedule).where(Schedule.schedule_id == name))
            await session.execute(
                delete(ScheduleRun).where(ScheduleRun.schedule_id == name)
            )

    async def state(self, name, value=None):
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

    async def run(self, name, slot, *, run_id, status, correlation_id=None, error=None):
        from datetime import datetime, timezone

        stamp = datetime.now(timezone.utc).isoformat()
        async with self._write((name,)) as session:
            row = await session.get(ScheduleRun, run_id)
            if row is None:
                row = ScheduleRun(
                    run_id=run_id,
                    schedule_id=name,
                    slot=slot,
                    started_at=stamp,
                    status=status,
                    correlation_id=correlation_id,
                )
                session.add(row)
            row.status = status
            row.error = error
            if status != "running":
                row.finished_at = stamp
            # Include the newly inserted attempt even with autoflush disabled.
            await session.flush()
            # Retain the latest 100 attempts per schedule.
            stale = (
                (
                    await session.execute(
                        select(ScheduleRun.run_id)
                        .where(ScheduleRun.schedule_id == name)
                        .order_by(
                            ScheduleRun.started_at.desc(), ScheduleRun.run_id.desc()
                        )
                        .offset(100)
                    )
                )
                .scalars()
                .all()
            )
            if stale:
                await session.execute(
                    delete(ScheduleRun).where(ScheduleRun.run_id.in_(stale))
                )

    async def history(self, name, limit=20):
        async with self.db.session_manager() as session:
            rows = (
                (
                    await session.execute(
                        select(ScheduleRun)
                        .where(ScheduleRun.schedule_id == name)
                        .order_by(
                            ScheduleRun.started_at.desc(), ScheduleRun.run_id.desc()
                        )
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [
                {
                    k: getattr(r, k)
                    for k in (
                        "run_id",
                        "schedule_id",
                        "slot",
                        "status",
                        "started_at",
                        "finished_at",
                        "correlation_id",
                        "error",
                    )
                }
                for r in rows
            ]

    async def recover(self):
        """Record interrupted attempts once on application startup."""
        state = self.storage._scheduler_state if self.storage is not None else None
        if state is not None and state.scheduler.count == 0:
            return
        async with self.db.session_manager() as session:
            has_running_run = (
                await session.scalar(
                    select(ScheduleRun.run_id)
                    .where(ScheduleRun.status == "running")
                    .limit(1)
                )
            ) is not None
            if not has_running_run:
                schedules = (await session.execute(select(Schedule))).scalars().all()
                has_interrupted_schedule = any(
                    row.state.get("status") == "running" or row.state.get("lease")
                    for row in schedules
                )
                if not has_interrupted_schedule:
                    return

        async with self._write() as session:
            rows = (
                (
                    await session.execute(
                        select(ScheduleRun).where(ScheduleRun.status == "running")
                    )
                )
                .scalars()
                .all()
            )
            from datetime import datetime, timezone

            for row in rows:
                row.status = "interrupted"
                row.finished_at = datetime.now(timezone.utc).isoformat()
                row.error = "Application stopped before the task completed."
            from ...scheduler.runner import clear_lease

            schedules = (await session.execute(select(Schedule))).scalars().all()
            for row in schedules:
                if row.state.get("status") == "running" or row.state.get("lease"):
                    value = dict(row.state)
                    clear_lease(value)
                    row.state = dict(
                        value,
                        status="interrupted",
                        error="Application stopped before the task completed.",
                    )
