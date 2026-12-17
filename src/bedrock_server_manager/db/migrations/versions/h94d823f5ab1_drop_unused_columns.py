"""Drop unused columns and add missing query indexes and constraints.

Revision ID: h94d823f5ab1
Revises: g83c712e49a0
"""

import sqlalchemy as sa
from alembic import op

revision = "h94d823f5ab1"
down_revision = "g83c712e49a0"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("schedules") as batch_op:
        batch_op.drop_column("legacy_server")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("last_seen")
    with op.batch_alter_table("plugins") as batch_op:
        batch_op.drop_column("description")

    # Deduplicate any existing (server_id, xuid) pairs before adding unique constraint.
    connection = op.get_bind()
    server_bans = sa.table(
        "server_bans",
        sa.column("id", sa.Integer),
        sa.column("server_id", sa.Integer),
        sa.column("xuid", sa.String),
    )
    rows = connection.execute(
        sa.select(
            server_bans.c.id, server_bans.c.server_id, server_bans.c.xuid
        ).order_by(server_bans.c.id.desc())
    ).all()
    seen: set[tuple[object, object]] = set()
    dup_ids: list[int] = []
    for row_id, srv_id, xuid in rows:
        if srv_id is None or xuid is None:
            continue
        pair = (srv_id, xuid)
        if pair in seen:
            dup_ids.append(row_id)
        else:
            seen.add(pair)
    if dup_ids:
        connection.execute(server_bans.delete().where(server_bans.c.id.in_(dup_ids)))

    with op.batch_alter_table("server_bans") as batch_op:
        batch_op.create_unique_constraint(
            "uq_server_bans_server_xuid", ["server_id", "xuid"]
        )

    op.create_index("ix_login_sessions_expires_at", "login_sessions", ["expires_at"])
    op.create_index(
        "ix_auth_security_events_timestamp", "auth_security_events", ["timestamp"]
    )
    op.create_index("ix_audit_logs_timestamp", "audit_logs", ["timestamp"])
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index(
        "ix_schedule_runs_schedule_started_run",
        "schedule_runs",
        ["schedule_id", "started_at", "run_id"],
    )


def downgrade():
    op.drop_index("ix_schedule_runs_schedule_started_run", table_name="schedule_runs")
    op.drop_index("ix_audit_logs_user_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_timestamp", table_name="audit_logs")
    op.drop_index(
        "ix_auth_security_events_timestamp", table_name="auth_security_events"
    )
    op.drop_index("ix_login_sessions_expires_at", table_name="login_sessions")

    with op.batch_alter_table("server_bans") as batch_op:
        batch_op.drop_constraint("uq_server_bans_server_xuid", type_="unique")

    with op.batch_alter_table("plugins") as batch_op:
        batch_op.add_column(sa.Column("description", sa.Text(), nullable=True))
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("last_seen", sa.DateTime(), nullable=True))
    with op.batch_alter_table("schedules") as batch_op:
        batch_op.add_column(sa.Column("legacy_server", sa.String(160), nullable=True))
