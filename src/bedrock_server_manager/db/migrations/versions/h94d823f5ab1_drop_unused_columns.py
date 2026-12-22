"""Drop unused columns and reconcile constraints, types, and query indexes.

Revision ID: h94d823f5ab1
Revises: g83c712e49a0
"""

import sqlalchemy as sa
from alembic import op

revision = "h94d823f5ab1"
down_revision = "g83c712e49a0"
branch_labels = None
depends_on = None

_NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    # Validate existing passkey credentials before running any DDL/DML so engines without
    # transactional DDL (MySQL/MariaDB) are never left partially migrated on failure.
    passkey_uqs = [
        uq["name"] or "uq_passkey_credentials_credential_id"
        for uq in inspector.get_unique_constraints("passkey_credentials")
        if uq["column_names"] == ["credential_id"]
        and uq["name"] != "ix_passkey_credentials_credential_id"
    ]
    cred_col = next(
        (
            col
            for col in inspector.get_columns("passkey_credentials")
            if col["name"] == "credential_id"
        ),
        None,
    )
    cred_length = getattr(cred_col["type"], "length", None) if cred_col else None
    needs_narrowing = cred_length is not None and cred_length != 768
    if needs_narrowing:
        passkey_table = sa.table(
            "passkey_credentials",
            sa.column("id", sa.String),
            sa.column("credential_id", sa.String),
        )
        oversized = [
            row.id
            for row in connection.execute(
                sa.select(passkey_table.c.id, passkey_table.c.credential_id)
            )
            if row.credential_id is not None and len(row.credential_id) > 768
        ]
        if oversized:
            raise RuntimeError(
                "Cannot narrow passkey_credentials.credential_id to 768 characters: "
                f"{len(oversized)} existing passkey record(s) exceed 768 characters. "
                "Remove and re-register those passkeys before upgrading."
            )

    with op.batch_alter_table("schedules") as batch_op:
        batch_op.drop_column("legacy_server")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("last_seen")
    with op.batch_alter_table("plugins") as batch_op:
        batch_op.drop_column("description")

    # Deduplicate any existing (server_id, xuid) pairs before adding unique constraint.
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

    ban_fk_names = [
        fk["name"] or "fk_server_bans_server_id_servers"
        for fk in inspector.get_foreign_keys("server_bans")
        if fk["constrained_columns"] == ["server_id"]
    ]
    with op.batch_alter_table(
        "server_bans", naming_convention=_NAMING_CONVENTION
    ) as batch_op:
        for fk_name in ban_fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_server_bans_server_id_servers",
            "servers",
            ["server_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.alter_column(
            "banned_at",
            existing_type=sa.DateTime(),
            type_=sa.DateTime(timezone=True),
            existing_nullable=True,
            postgresql_using="banned_at AT TIME ZONE 'UTC'",
        )
        batch_op.create_unique_constraint(
            "uq_server_bans_server_xuid", ["server_id", "xuid"]
        )

    audit_fk_names = [
        fk["name"] or "fk_audit_logs_user_id_users"
        for fk in inspector.get_foreign_keys("audit_logs")
        if fk["constrained_columns"] == ["user_id"]
    ]
    with op.batch_alter_table(
        "audit_logs", naming_convention=_NAMING_CONVENTION
    ) as batch_op:
        for fk_name in audit_fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_audit_logs_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.alter_column(
            "timestamp",
            existing_type=sa.DateTime(),
            type_=sa.DateTime(timezone=True),
            existing_nullable=True,
            postgresql_using="timestamp AT TIME ZONE 'UTC'",
        )

    # Reconcile passkey_credentials.credential_id for 4.1.x DBs created with String(1400)
    # and a duplicate inline UNIQUE constraint in addition to ix_passkey_credentials_credential_id.
    if passkey_uqs or needs_narrowing:
        with op.batch_alter_table(
            "passkey_credentials", naming_convention=_NAMING_CONVENTION
        ) as batch_op:
            for uq_name in passkey_uqs:
                batch_op.drop_constraint(uq_name, type_="unique")
            if needs_narrowing:
                batch_op.alter_column(
                    "credential_id",
                    existing_type=sa.String(cred_length),
                    type_=sa.String(768),
                    existing_nullable=False,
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
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    op.drop_index("ix_schedule_runs_schedule_started_run", table_name="schedule_runs")
    op.drop_index("ix_audit_logs_user_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_timestamp", table_name="audit_logs")
    op.drop_index(
        "ix_auth_security_events_timestamp", table_name="auth_security_events"
    )
    op.drop_index("ix_login_sessions_expires_at", table_name="login_sessions")

    audit_fk_names = [
        fk["name"] or "fk_audit_logs_user_id_users"
        for fk in inspector.get_foreign_keys("audit_logs")
        if fk["constrained_columns"] == ["user_id"]
    ]
    with op.batch_alter_table(
        "audit_logs", naming_convention=_NAMING_CONVENTION
    ) as batch_op:
        batch_op.alter_column(
            "timestamp",
            existing_type=sa.DateTime(timezone=True),
            type_=sa.DateTime(),
            existing_nullable=True,
            postgresql_using="timestamp AT TIME ZONE 'UTC'",
        )
        for fk_name in audit_fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_audit_logs_user_id_users",
            "users",
            ["user_id"],
            ["id"],
        )

    ban_fk_names = [
        fk["name"] or "fk_server_bans_server_id_servers"
        for fk in inspector.get_foreign_keys("server_bans")
        if fk["constrained_columns"] == ["server_id"]
    ]
    with op.batch_alter_table(
        "server_bans", naming_convention=_NAMING_CONVENTION
    ) as batch_op:
        batch_op.drop_constraint("uq_server_bans_server_xuid", type_="unique")
        batch_op.alter_column(
            "banned_at",
            existing_type=sa.DateTime(timezone=True),
            type_=sa.DateTime(),
            existing_nullable=True,
            postgresql_using="banned_at AT TIME ZONE 'UTC'",
        )
        for fk_name in ban_fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_server_bans_server_id_servers",
            "servers",
            ["server_id"],
            ["id"],
        )

    with op.batch_alter_table("plugins") as batch_op:
        batch_op.add_column(sa.Column("description", sa.Text(), nullable=True))
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("last_seen", sa.DateTime(), nullable=True))
    with op.batch_alter_table("schedules") as batch_op:
        batch_op.add_column(sa.Column("legacy_server", sa.String(160), nullable=True))
