"""Migrate scheduler to multi-target execution_groups and target_executions.

Revision ID: m49c378e0fa6
Revises: l38b267d9ef5
"""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "m49c378e0fa6"
down_revision = "l38b267d9ef5"
branch_labels = None
depends_on = None

_TARGETLESS_TASKS = {
    "system:prune_downloads",
    "system:sync_marketplace_sources",
    "player:scan",
}


def _default_execution() -> dict:
    return {
        "mode": "parallel",
        "delay_seconds": 0,
        "max_concurrency": None,
        "continue_on_failure": True,
        "overlap_policy": "skip",
    }


def _idempotency_key(slot: str, target_key: str) -> str:
    raw = f"{slot}:{target_key}"
    if len(raw) <= 255:
        return raw
    digest = hashlib.sha256(raw.encode()).hexdigest()[:24]
    return f"{slot[:200]}:{digest}"


def _parse_json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return {}
    if isinstance(value, dict):
        return dict(value)
    return {}


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    if not inspector.has_table("execution_groups"):
        op.create_table(
            "execution_groups",
            sa.Column("group_id", sa.String(32), primary_key=True),
            sa.Column("schedule_id", sa.String(100), nullable=False),
            sa.Column("slot", sa.String(200), nullable=False),
            sa.Column(
                "trigger_type",
                sa.String(24),
                nullable=False,
                server_default="scheduled",
            ),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column(
                "execution_mode",
                sa.String(24),
                nullable=False,
                server_default="parallel",
            ),
            sa.Column(
                "delay_seconds", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column("max_concurrency", sa.Integer(), nullable=True),
            sa.Column(
                "continue_on_failure",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "total_targets", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "completed_targets", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "failed_targets", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "skipped_targets", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column("created_at", sa.String(40), nullable=False),
            sa.Column("started_at", sa.String(40), nullable=True),
            sa.Column("finished_at", sa.String(40), nullable=True),
            sa.Column("correlation_id", sa.String(160), nullable=True),
            sa.Column("error", sa.String(500), nullable=True),
        )
        op.create_index(
            "ix_execution_groups_schedule_id",
            "execution_groups",
            ["schedule_id"],
        )
        op.create_index("ix_execution_groups_slot", "execution_groups", ["slot"])
        op.create_index("ix_execution_groups_status", "execution_groups", ["status"])
        op.create_index(
            "ix_execution_groups_created_at", "execution_groups", ["created_at"]
        )
        op.create_index(
            "ix_execution_groups_schedule_created_group",
            "execution_groups",
            ["schedule_id", "created_at", "group_id"],
        )

    if not inspector.has_table("target_executions"):
        op.create_table(
            "target_executions",
            sa.Column("execution_id", sa.String(32), primary_key=True),
            sa.Column("group_id", sa.String(32), nullable=False),
            sa.Column("schedule_id", sa.String(100), nullable=False),
            sa.Column("target_key", sa.String(200), nullable=False),
            sa.Column("target_payload", sa.JSON(), nullable=True),
            sa.Column(
                "sequence_index", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("lease", sa.String(64), nullable=True),
            sa.Column("lease_expires_at", sa.String(40), nullable=True),
            sa.Column("not_before", sa.String(40), nullable=True),
            sa.Column("next_retry_at", sa.String(40), nullable=True),
            sa.Column("idempotency_key", sa.String(255), nullable=False),
            sa.Column("started_at", sa.String(40), nullable=True),
            sa.Column("finished_at", sa.String(40), nullable=True),
            sa.Column("correlation_id", sa.String(160), nullable=True),
            sa.Column("error", sa.String(500), nullable=True),
            sa.ForeignKeyConstraint(
                ["group_id"],
                ["execution_groups.group_id"],
                name="fk_target_executions_group_id_execution_groups",
                ondelete="CASCADE",
            ),
        )
        op.create_index(
            "ix_target_executions_group_id", "target_executions", ["group_id"]
        )
        op.create_index(
            "ix_target_executions_schedule_id", "target_executions", ["schedule_id"]
        )
        op.create_index("ix_target_executions_status", "target_executions", ["status"])
        op.create_index(
            "ix_target_executions_not_before", "target_executions", ["not_before"]
        )
        op.create_index(
            "ix_target_executions_idempotency_key",
            "target_executions",
            ["idempotency_key"],
        )
        op.create_index(
            "ix_target_executions_group_seq",
            "target_executions",
            ["group_id", "sequence_index"],
        )
        op.create_index(
            "ix_target_executions_status_not_before",
            "target_executions",
            ["status", "not_before"],
        )

    schedule_servers: dict[str, str | None] = {}
    schedules_table = sa.table(
        "schedules",
        sa.column("schedule_id", sa.String(100)),
        sa.column("configuration", sa.JSON()),
        sa.column("state", sa.JSON()),
    )

    if inspector.has_table("schedules"):
        rows = connection.execute(
            sa.select(
                schedules_table.c.schedule_id,
                schedules_table.c.configuration,
                schedules_table.c.state,
            )
        ).fetchall()
        for schedule_id, raw_config, raw_state in rows:
            config = _parse_json(raw_config)
            state = _parse_json(raw_state)
            legacy_server = config.pop("server_name", None)
            config.pop("stagger_minutes", None)
            task_name = config.get("task", "")

            if "targets" not in config:
                if task_name in _TARGETLESS_TASKS or not legacy_server:
                    config["targets"] = None
                    schedule_servers[schedule_id] = None
                else:
                    config["targets"] = {"servers": [str(legacy_server)]}
                    schedule_servers[schedule_id] = str(legacy_server)
            else:
                targets = config.get("targets")
                if (
                    isinstance(targets, dict)
                    and isinstance(targets.get("servers"), list)
                    and targets["servers"]
                ):
                    schedule_servers[schedule_id] = str(targets["servers"][0])
                else:
                    schedule_servers[schedule_id] = legacy_server

            if "execution" not in config or not isinstance(config["execution"], dict):
                config["execution"] = _default_execution()

            new_sig = hashlib.sha256(
                json.dumps(config, sort_keys=True).encode()
            ).hexdigest()[:16]
            if state:
                state["configuration"] = new_sig

            connection.execute(
                schedules_table.update()
                .where(schedules_table.c.schedule_id == schedule_id)
                .values(configuration=config, state=state)
            )

    if inspector.has_table("schedule_runs"):
        schedule_runs_table = sa.table(
            "schedule_runs",
            sa.column("run_id", sa.String(32)),
            sa.column("schedule_id", sa.String(100)),
            sa.column("slot", sa.String(200)),
            sa.column("status", sa.String(24)),
            sa.column("started_at", sa.String(40)),
            sa.column("finished_at", sa.String(40)),
            sa.column("correlation_id", sa.String(160)),
            sa.column("error", sa.String(300)),
        )
        groups_table = sa.table(
            "execution_groups",
            sa.column("group_id", sa.String(32)),
            sa.column("schedule_id", sa.String(100)),
            sa.column("slot", sa.String(200)),
            sa.column("trigger_type", sa.String(24)),
            sa.column("status", sa.String(24)),
            sa.column("execution_mode", sa.String(24)),
            sa.column("delay_seconds", sa.Integer()),
            sa.column("max_concurrency", sa.Integer()),
            sa.column("continue_on_failure", sa.Boolean()),
            sa.column("total_targets", sa.Integer()),
            sa.column("completed_targets", sa.Integer()),
            sa.column("failed_targets", sa.Integer()),
            sa.column("skipped_targets", sa.Integer()),
            sa.column("created_at", sa.String(40)),
            sa.column("started_at", sa.String(40)),
            sa.column("finished_at", sa.String(40)),
            sa.column("correlation_id", sa.String(160)),
            sa.column("error", sa.String(500)),
        )
        targets_table = sa.table(
            "target_executions",
            sa.column("execution_id", sa.String(32)),
            sa.column("group_id", sa.String(32)),
            sa.column("schedule_id", sa.String(100)),
            sa.column("target_key", sa.String(200)),
            sa.column("target_payload", sa.JSON()),
            sa.column("sequence_index", sa.Integer()),
            sa.column("status", sa.String(24)),
            sa.column("attempts", sa.Integer()),
            sa.column("retry_count", sa.Integer()),
            sa.column("lease", sa.String(64)),
            sa.column("lease_expires_at", sa.String(40)),
            sa.column("not_before", sa.String(40)),
            sa.column("next_retry_at", sa.String(40)),
            sa.column("idempotency_key", sa.String(255)),
            sa.column("started_at", sa.String(40)),
            sa.column("finished_at", sa.String(40)),
            sa.column("correlation_id", sa.String(160)),
            sa.column("error", sa.String(500)),
        )

        run_rows = connection.execute(sa.select(schedule_runs_table)).fetchall()
        for row in run_rows:
            run_id = row.run_id
            schedule_id = row.schedule_id
            slot = row.slot
            status = row.status
            started_at = row.started_at
            finished_at = row.finished_at
            correlation_id = row.correlation_id
            error = row.error

            server_name = schedule_servers.get(schedule_id)
            if server_name:
                target_key = f"servers:{server_name}"
                target_payload = {"servers": server_name}
            else:
                target_key = "global"
                target_payload = None

            trigger_type = "manual" if str(slot).startswith("manual:") else "scheduled"
            completed_count = 1 if status == "completed" else 0
            failed_count = 1 if status in ("failed", "interrupted") else 0
            skipped_count = 1 if status in ("skipped", "cancelled") else 0

            connection.execute(
                groups_table.insert().values(
                    group_id=run_id,
                    schedule_id=schedule_id,
                    slot=slot,
                    trigger_type=trigger_type,
                    status=status,
                    execution_mode="parallel",
                    delay_seconds=0,
                    max_concurrency=None,
                    continue_on_failure=True,
                    total_targets=1,
                    completed_targets=completed_count,
                    failed_targets=failed_count,
                    skipped_targets=skipped_count,
                    created_at=started_at,
                    started_at=started_at,
                    finished_at=finished_at,
                    correlation_id=correlation_id,
                    error=error,
                )
            )
            connection.execute(
                targets_table.insert().values(
                    execution_id=run_id,
                    group_id=run_id,
                    schedule_id=schedule_id,
                    target_key=target_key,
                    target_payload=target_payload,
                    sequence_index=0,
                    status=status,
                    attempts=1,
                    retry_count=0,
                    lease=None,
                    lease_expires_at=None,
                    not_before=None,
                    next_retry_at=None,
                    idempotency_key=_idempotency_key(slot, target_key),
                    started_at=started_at,
                    finished_at=finished_at,
                    correlation_id=correlation_id,
                    error=error,
                )
            )

        op.drop_table("schedule_runs")


def downgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    if not inspector.has_table("schedule_runs"):
        op.create_table(
            "schedule_runs",
            sa.Column("run_id", sa.String(32), primary_key=True),
            sa.Column("schedule_id", sa.String(100), nullable=False),
            sa.Column("slot", sa.String(200), nullable=False),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column("started_at", sa.String(40), nullable=False),
            sa.Column("finished_at", sa.String(40), nullable=True),
            sa.Column("correlation_id", sa.String(160), nullable=True),
            sa.Column("error", sa.String(300), nullable=True),
        )
        op.create_index(
            "ix_schedule_runs_schedule_id", "schedule_runs", ["schedule_id"]
        )
        op.create_index("ix_schedule_runs_started_at", "schedule_runs", ["started_at"])
        op.create_index(
            "ix_schedule_runs_schedule_started_run",
            "schedule_runs",
            ["schedule_id", "started_at", "run_id"],
        )

    if inspector.has_table("execution_groups"):
        groups_table = sa.table(
            "execution_groups",
            sa.column("group_id", sa.String(32)),
            sa.column("schedule_id", sa.String(100)),
            sa.column("slot", sa.String(200)),
            sa.column("status", sa.String(24)),
            sa.column("created_at", sa.String(40)),
            sa.column("started_at", sa.String(40)),
            sa.column("finished_at", sa.String(40)),
            sa.column("correlation_id", sa.String(160)),
            sa.column("error", sa.String(500)),
        )
        schedule_runs_table = sa.table(
            "schedule_runs",
            sa.column("run_id", sa.String(32)),
            sa.column("schedule_id", sa.String(100)),
            sa.column("slot", sa.String(200)),
            sa.column("status", sa.String(24)),
            sa.column("started_at", sa.String(40)),
            sa.column("finished_at", sa.String(40)),
            sa.column("correlation_id", sa.String(160)),
            sa.column("error", sa.String(300)),
        )
        group_rows = connection.execute(sa.select(groups_table)).fetchall()
        for row in group_rows:
            status = "failed" if row.status == "partial" else row.status
            connection.execute(
                schedule_runs_table.insert().values(
                    run_id=row.group_id,
                    schedule_id=row.schedule_id,
                    slot=row.slot,
                    status=status[:24],
                    started_at=row.started_at or row.created_at,
                    finished_at=row.finished_at,
                    correlation_id=row.correlation_id,
                    error=row.error[:300] if row.error else None,
                )
            )

    if inspector.has_table("schedules"):
        schedules_table = sa.table(
            "schedules",
            sa.column("schedule_id", sa.String(100)),
            sa.column("configuration", sa.JSON()),
        )
        rows = connection.execute(
            sa.select(schedules_table.c.schedule_id, schedules_table.c.configuration)
        ).fetchall()
        for schedule_id, raw_config in rows:
            config = _parse_json(raw_config)
            targets = config.pop("targets", None)
            config.pop("execution", None)
            server_name = ""
            if isinstance(targets, dict):
                servers = targets.get("servers")
                if isinstance(servers, list) and servers:
                    server_name = str(servers[0])
            config["server_name"] = server_name or "default"
            config["stagger_minutes"] = 0
            connection.execute(
                schedules_table.update()
                .where(schedules_table.c.schedule_id == schedule_id)
                .values(configuration=config)
            )

    if inspector.has_table("target_executions"):
        op.drop_table("target_executions")
    if inspector.has_table("execution_groups"):
        op.drop_table("execution_groups")
