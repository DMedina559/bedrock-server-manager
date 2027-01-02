"""Consolidated 4.2 schema migration.

Combines all 4.2 schema changes on top of the 4.1 revision (``g83c712e49a0``):
- Drop unused columns and reconcile constraints, timezone-aware types, passkey
  credential narrowing, and query indexes.
- Add ``account_permissions``, invitation permission columns,
  ``marketplace_sources`` (including the credential transaction revision marker),
  and ``marketplace_installations``.
- Add player metadata, user linking, activity timestamps, custom data,
  ``servers.last_player_activity_at``, and ``player_sessions``.
- Replace ``schedule_runs`` with ``execution_groups`` and ``target_executions``,
  migrating legacy schedule configurations (including rewriting slot signatures
  in ``schedules.state`` to prevent duplicate runs after upgrade) and
  backfilling historical runs. Note: 4.1 ``schedule_runs`` did not record the
  historical server name per run, so backfilled historical targets are inferred
  from each schedule's configuration at migration time.

Revision ID: h94d823f5ab1
Revises: g83c712e49a0
"""

import hashlib
import json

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

_TARGETLESS_TASKS = {
    "system:prune_downloads",
    "system:sync_marketplace_sources",
    "player:scan",
}

# 32-bit Integer UNIX epoch and uint32 counter columns widened to BigInteger
# for Year-2038 / uint32 safety on PostgreSQL and MariaDB.
# Format: (table_name, [(column_name, nullable, server_default), ...])
_BIGINT_COLUMN_SPECS: tuple[
    tuple[str, tuple[tuple[str, bool, str | None], ...]], ...
] = (
    ("registration_tokens", (("expires", True, None),)),
    (
        "integration_tokens",
        (
            ("created_at", False, None),
            ("expires_at", True, None),
            ("last_used_at", True, None),
            ("revoked_at", True, None),
        ),
    ),
    (
        "login_sessions",
        (
            ("created_at", False, None),
            ("last_seen_at", False, None),
            ("expires_at", False, None),
            ("verified_at", False, None),
            ("revoked_at", True, None),
        ),
    ),
    ("account_security", (("pending_until", True, None),)),
    ("auth_throttle", (("window", False, None),)),
    ("auth_security_events", (("timestamp", False, None),)),
    (
        "trusted_devices",
        (
            ("created_at", False, None),
            ("last_used_at", False, None),
            ("expires_at", False, None),
            ("revoked_at", True, None),
        ),
    ),
    (
        "passkey_credentials",
        (
            ("sign_count", False, "0"),
            ("created_at", False, None),
            ("last_used_at", True, None),
            ("revoked_at", True, None),
        ),
    ),
    (
        "passkey_challenges",
        (
            ("created_at", False, None),
            ("expires_at", False, None),
        ),
    ),
)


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

    # ------------------------------------------------------------------
    # 1. Validate passkey credentials before any DDL/DML so engines without
    #    transactional DDL (MySQL/MariaDB) never end up partially migrated.
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # 2. Drop unused columns and reconcile constraints, types, & indexes
    # ------------------------------------------------------------------
    sched_cols = {col["name"] for col in inspector.get_columns("schedules")}
    if "legacy_server" in sched_cols:
        with op.batch_alter_table("schedules") as batch_op:
            batch_op.drop_column("legacy_server")

    user_cols = {col["name"] for col in inspector.get_columns("users")}
    if "last_seen" in user_cols:
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("last_seen")

    plugin_cols = {col["name"] for col in inspector.get_columns("plugins")}
    if "description" in plugin_cols:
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

    ban_cols = {col["name"] for col in inspector.get_columns("server_bans")}
    ban_indexes = {idx["name"] for idx in inspector.get_indexes("server_bans")}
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
        if "expires_at" not in ban_cols:
            batch_op.add_column(
                sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "banned_by_user_id" not in ban_cols:
            batch_op.add_column(
                sa.Column("banned_by_user_id", sa.Integer(), nullable=True)
            )
            batch_op.create_foreign_key(
                "fk_server_bans_banned_by_user_id_users",
                "users",
                ["banned_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "unban_schedule_id" not in ban_cols:
            batch_op.add_column(
                sa.Column("unban_schedule_id", sa.String(length=100), nullable=True)
            )
        if "ix_server_bans_expires_at" not in ban_indexes:
            batch_op.create_index("ix_server_bans_expires_at", ["expires_at"])
        if "ix_server_bans_banned_by_user_id" not in ban_indexes:
            batch_op.create_index(
                "ix_server_bans_banned_by_user_id", ["banned_by_user_id"]
            )
        if "ix_server_bans_unban_schedule_id" not in ban_indexes:
            batch_op.create_index(
                "ix_server_bans_unban_schedule_id", ["unban_schedule_id"]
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

    login_indexes = {idx["name"] for idx in inspector.get_indexes("login_sessions")}
    if "ix_login_sessions_expires_at" not in login_indexes:
        op.create_index(
            "ix_login_sessions_expires_at", "login_sessions", ["expires_at"]
        )

    auth_evt_indexes = {
        idx["name"] for idx in inspector.get_indexes("auth_security_events")
    }
    if "ix_auth_security_events_timestamp" not in auth_evt_indexes:
        op.create_index(
            "ix_auth_security_events_timestamp", "auth_security_events", ["timestamp"]
        )

    audit_indexes = {idx["name"] for idx in inspector.get_indexes("audit_logs")}
    if "ix_audit_logs_timestamp" not in audit_indexes:
        op.create_index("ix_audit_logs_timestamp", "audit_logs", ["timestamp"])
    if "ix_audit_logs_user_id" not in audit_indexes:
        op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])

    # Widen 32-bit Integer UNIX epoch & uint32 sign_count columns to BigInteger.
    for table_name, columns in _BIGINT_COLUMN_SPECS:
        with op.batch_alter_table(table_name) as batch_op:
            for col_name, nullable, srv_default in columns:
                batch_op.alter_column(
                    col_name,
                    existing_type=sa.Integer(),
                    type_=sa.BigInteger(),
                    existing_nullable=nullable,
                    existing_server_default=srv_default,
                )

    # ------------------------------------------------------------------
    # 3. Account permissions, invitation permissions, & marketplace tables
    # ------------------------------------------------------------------
    if not inspector.has_table("account_permissions"):
        op.create_table(
            "account_permissions",
            sa.Column("owner_id", sa.String(length=32), nullable=False),
            sa.Column(
                "mode", sa.String(length=16), nullable=False, server_default="role"
            ),
            sa.Column("permissions", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("owner_id"),
        )

    reg_cols = {col["name"] for col in inspector.get_columns("registration_tokens")}
    if "permission_mode" not in reg_cols:
        op.add_column(
            "registration_tokens",
            sa.Column("permission_mode", sa.String(length=16), nullable=True),
        )
    if "permissions" not in reg_cols:
        op.add_column(
            "registration_tokens",
            sa.Column("permissions", sa.JSON(), nullable=True),
        )

    if not inspector.has_table("marketplace_sources"):
        op.create_table(
            "marketplace_sources",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("source_type", sa.String(length=32), nullable=False),
            sa.Column(
                "mode",
                sa.String(length=32),
                nullable=False,
                server_default="catalog",
            ),
            sa.Column("location", sa.String(length=1024), nullable=False),
            sa.Column("ref", sa.String(length=255), nullable=True),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "allow_insecure",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "has_credentials",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("credential_revision", sa.String(length=32), nullable=True),
            sa.Column("etag", sa.String(length=255), nullable=True),
            sa.Column("cached_catalog", sa.JSON(), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name"),
        )
        op.create_index(
            "ix_marketplace_sources_name",
            "marketplace_sources",
            ["name"],
            unique=True,
        )
    elif "credential_revision" not in {
        column["name"] for column in inspector.get_columns("marketplace_sources")
    }:
        op.add_column(
            "marketplace_sources",
            sa.Column("credential_revision", sa.String(length=32), nullable=True),
        )

    if not inspector.has_table("marketplace_installations"):
        op.create_table(
            "marketplace_installations",
            sa.Column("plugin_name", sa.String(length=255), nullable=False),
            sa.Column("source_id", sa.String(length=36), nullable=True),
            sa.Column("source_name", sa.String(length=120), nullable=True),
            sa.Column("source_plugin_id", sa.String(length=255), nullable=False),
            sa.Column("installed_version", sa.String(length=100), nullable=True),
            sa.Column("installed_ref", sa.String(length=255), nullable=True),
            sa.Column("sha256", sa.String(length=64), nullable=True),
            sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["source_id"], ["marketplace_sources.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("plugin_name"),
        )
        op.create_index(
            "ix_marketplace_installations_source_id",
            "marketplace_installations",
            ["source_id"],
            unique=False,
        )

    # ------------------------------------------------------------------
    # 4. Player metadata, activity, custom data, & player_sessions
    # ------------------------------------------------------------------
    player_cols = {col["name"] for col in inspector.get_columns("players")}
    player_indexes = {idx["name"] for idx in inspector.get_indexes("players")}
    player_fks = {
        tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys("players")
    }

    with op.batch_alter_table("players", naming_convention=_NAMING_CONVENTION) as batch:
        if "alias" not in player_cols:
            batch.add_column(sa.Column("alias", sa.String(length=80), nullable=True))
        if "notes" not in player_cols:
            batch.add_column(sa.Column("notes", sa.Text(), nullable=True))
        if "user_id" not in player_cols:
            batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        if "first_seen_at" not in player_cols:
            batch.add_column(
                sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "last_seen_at" not in player_cols:
            batch.add_column(
                sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "last_server" not in player_cols:
            batch.add_column(
                sa.Column("last_server", sa.String(length=255), nullable=True)
            )
        if "custom" not in player_cols:
            batch.add_column(sa.Column("custom", sa.JSON(), nullable=True))
        if ("user_id",) not in player_fks:
            batch.create_foreign_key(
                "fk_players_user_id_users",
                "users",
                ["user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "ix_players_alias" not in player_indexes:
            batch.create_index("ix_players_alias", ["alias"], unique=False)
        if "ix_players_user_id" not in player_indexes:
            batch.create_index("ix_players_user_id", ["user_id"], unique=False)
        if "ix_players_last_seen_at" not in player_indexes:
            batch.create_index(
                "ix_players_last_seen_at", ["last_seen_at"], unique=False
            )
        if "ix_players_last_server" not in player_indexes:
            batch.create_index("ix_players_last_server", ["last_server"], unique=False)

    server_cols = {col["name"] for col in inspector.get_columns("servers")}
    server_indexes = {idx["name"] for idx in inspector.get_indexes("servers")}
    if "last_player_activity_at" not in server_cols:
        op.add_column(
            "servers",
            sa.Column(
                "last_player_activity_at", sa.DateTime(timezone=True), nullable=True
            ),
        )
    if "ix_servers_last_player_activity_at" not in server_indexes:
        op.create_index(
            "ix_servers_last_player_activity_at",
            "servers",
            ["last_player_activity_at"],
            unique=False,
        )

    if not inspector.has_table("player_sessions"):
        op.create_table(
            "player_sessions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("player_id", sa.Integer(), nullable=False),
            sa.Column("server_name", sa.String(length=255), nullable=False),
            sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("duration_seconds", sa.Integer(), nullable=True),
            sa.Column("disconnect_reason", sa.String(length=64), nullable=True),
            sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_player_sessions_id", "player_sessions", ["id"], unique=False
        )
        op.create_index(
            "ix_player_sessions_player_id",
            "player_sessions",
            ["player_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_sessions_server_name",
            "player_sessions",
            ["server_name"],
            unique=False,
        )
        op.create_index(
            "ix_player_sessions_connected_at",
            "player_sessions",
            ["connected_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_sessions_disconnected_at",
            "player_sessions",
            ["disconnected_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_sessions_player_connected",
            "player_sessions",
            ["player_id", "connected_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_sessions_server_open",
            "player_sessions",
            ["server_name", "disconnected_at"],
            unique=False,
        )

    if not inspector.has_table("player_moderation_events"):
        op.create_table(
            "player_moderation_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("player_id", sa.Integer(), nullable=True),
            sa.Column("xuid", sa.String(length=20), nullable=True),
            sa.Column("player_name", sa.String(length=80), nullable=False),
            sa.Column("server_name", sa.String(length=255), nullable=True),
            sa.Column("action", sa.String(length=32), nullable=False),
            sa.Column("reason", sa.String(length=500), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("actor_user_id", sa.Integer(), nullable=True),
            sa.Column("actor_username", sa.String(length=100), nullable=True),
            sa.Column(
                "status",
                sa.String(length=20),
                nullable=False,
                server_default="active",
            ),
            sa.Column("resolution_note", sa.String(length=500), nullable=True),
            sa.Column("resolved_by", sa.String(length=100), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["actor_user_id"], ["users.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_player_moderation_events_id",
            "player_moderation_events",
            ["id"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_player_id",
            "player_moderation_events",
            ["player_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_xuid",
            "player_moderation_events",
            ["xuid"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_player_name",
            "player_moderation_events",
            ["player_name"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_server_name",
            "player_moderation_events",
            ["server_name"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_action",
            "player_moderation_events",
            ["action"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_actor_user_id",
            "player_moderation_events",
            ["actor_user_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_status",
            "player_moderation_events",
            ["status"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_created_at",
            "player_moderation_events",
            ["created_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_player_created",
            "player_moderation_events",
            ["player_id", "created_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_moderation_events_xuid_created",
            "player_moderation_events",
            ["xuid", "created_at"],
            unique=False,
        )

    if not inspector.has_table("player_groups"):
        op.create_table(
            "player_groups",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=80), nullable=False),
            sa.Column("color", sa.String(length=16), nullable=True),
            sa.Column("description", sa.String(length=500), nullable=True),
            sa.Column(
                "is_public",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name"),
        )
        op.create_index("ix_player_groups_id", "player_groups", ["id"], unique=False)
        op.create_index("ix_player_groups_name", "player_groups", ["name"], unique=True)

    if not inspector.has_table("player_group_members"):
        op.create_table(
            "player_group_members",
            sa.Column("group_id", sa.Integer(), nullable=False),
            sa.Column("player_id", sa.Integer(), nullable=False),
            sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["group_id"], ["player_groups.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("group_id", "player_id"),
        )
        op.create_index(
            "ix_player_group_members_group_id",
            "player_group_members",
            ["group_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_group_members_player_id",
            "player_group_members",
            ["player_id"],
            unique=False,
        )

    if not inspector.has_table("player_server_stats"):
        op.create_table(
            "player_server_stats",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("player_id", sa.Integer(), nullable=False),
            sa.Column("server_name", sa.String(length=255), nullable=False),
            sa.Column(
                "total_sessions",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "total_playtime_seconds",
                sa.BigInteger(),
                nullable=False,
                server_default="0",
            ),
            sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "player_id",
                "server_name",
                name="uq_player_server_stats_player_server",
            ),
        )
        op.create_index(
            "ix_player_server_stats_id",
            "player_server_stats",
            ["id"],
            unique=False,
        )
        op.create_index(
            "ix_player_server_stats_player_id",
            "player_server_stats",
            ["player_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_server_stats_server_name",
            "player_server_stats",
            ["server_name"],
            unique=False,
        )
        if inspector.has_table("player_sessions"):
            op.execute(sa.text("""
                    INSERT INTO player_server_stats (
                        player_id,
                        server_name,
                        total_sessions,
                        total_playtime_seconds,
                        first_seen_at,
                        last_seen_at
                    )
                    SELECT
                        player_id,
                        server_name,
                        COUNT(*) AS total_sessions,
                        COALESCE(SUM(COALESCE(duration_seconds, 0)), 0) AS total_playtime_seconds,
                        MIN(connected_at) AS first_seen_at,
                        MAX(disconnected_at) AS last_seen_at
                    FROM player_sessions
                    WHERE disconnected_at IS NOT NULL
                    GROUP BY player_id, server_name
                    """))

    if not inspector.has_table("player_name_history"):
        op.create_table(
            "player_name_history",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("player_id", sa.Integer(), nullable=False),
            sa.Column("xuid", sa.String(length=20), nullable=True),
            sa.Column("old_name", sa.String(length=80), nullable=False),
            sa.Column("new_name", sa.String(length=80), nullable=False),
            sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "source",
                sa.String(length=20),
                nullable=False,
                server_default="observed",
            ),
            sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_player_name_history_id",
            "player_name_history",
            ["id"],
            unique=False,
        )
        op.create_index(
            "ix_player_name_history_player_id",
            "player_name_history",
            ["player_id"],
            unique=False,
        )
        op.create_index(
            "ix_player_name_history_xuid",
            "player_name_history",
            ["xuid"],
            unique=False,
        )
        op.create_index(
            "ix_player_name_history_old_name",
            "player_name_history",
            ["old_name"],
            unique=False,
        )
        op.create_index(
            "ix_player_name_history_changed_at",
            "player_name_history",
            ["changed_at"],
            unique=False,
        )
        op.create_index(
            "ix_player_name_history_player_changed",
            "player_name_history",
            ["player_id", "changed_at"],
            unique=False,
        )

    # ------------------------------------------------------------------
    # 5. Multi-target scheduler: execution_groups & target_executions
    # ------------------------------------------------------------------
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
            sa.Column("task_name", sa.String(160), nullable=True),
            sa.Column("options_snapshot", sa.JSON(), nullable=True),
            sa.Column("config_revision", sa.String(32), nullable=True),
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
    schedule_meta: dict[str, tuple[str | None, dict | None, str | None]] = {}
    schedules_table = sa.table(
        "schedules",
        sa.column("schedule_id", sa.String(100)),
        sa.column("configuration", sa.JSON()),
        sa.column("state", sa.JSON()),
    )

    def _rewrite_slot_signature(
        slot_val, sched_id: str, old_sig: str | None, new_sig: str
    ):
        if not isinstance(slot_val, str) or not old_sig or old_sig == new_sig:
            return slot_val
        old_prefix = f"schedule:{sched_id}:{old_sig}:"
        if slot_val.startswith(old_prefix):
            return f"schedule:{sched_id}:{new_sig}:" + slot_val[len(old_prefix) :]
        return slot_val

    if inspector.has_table("schedules"):
        sched_rows = connection.execute(
            sa.select(
                schedules_table.c.schedule_id,
                schedules_table.c.configuration,
                schedules_table.c.state,
            )
        ).fetchall()
        for schedule_id, raw_config, raw_state in sched_rows:
            config = _parse_json(raw_config)
            state = _parse_json(raw_state)
            old_sig = (
                state.get("configuration")
                or hashlib.sha256(
                    json.dumps(config, sort_keys=True).encode()
                ).hexdigest()[:16]
            )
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
            schedule_meta[schedule_id] = (
                task_name or None,
                dict(config.get("options") or {}),
                new_sig,
            )
            if state:
                state["configuration"] = new_sig
                if "slot" in state:
                    state["slot"] = _rewrite_slot_signature(
                        state["slot"], schedule_id, old_sig, new_sig
                    )
                if "last_planned_slot" in state:
                    state["last_planned_slot"] = _rewrite_slot_signature(
                        state["last_planned_slot"], schedule_id, old_sig, new_sig
                    )
                if isinstance(state.get("completed_slots"), list):
                    rewritten = [
                        _rewrite_slot_signature(s, schedule_id, old_sig, new_sig)
                        for s in state["completed_slots"]
                    ]
                    state["completed_slots"] = rewritten
                    if rewritten and not state.get("last_planned_slot"):
                        state["last_planned_slot"] = rewritten[-1]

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
            sa.column("task_name", sa.String(160)),
            sa.column("options_snapshot", sa.JSON()),
            sa.column("config_revision", sa.String(32)),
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

            task_snap, opts_snap, rev_snap = schedule_meta.get(
                schedule_id, (None, None, None)
            )
            connection.execute(
                groups_table.insert().values(
                    group_id=run_id,
                    schedule_id=schedule_id,
                    slot=slot,
                    trigger_type=trigger_type,
                    status=status,
                    task_name=task_snap,
                    options_snapshot=opts_snap,
                    config_revision=rev_snap,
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

    # ------------------------------------------------------------------
    # 1. Restore schedule_runs and legacy schedules.configuration
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # 2. Drop player_moderation_events, player_sessions, server activity, & player metadata
    # ------------------------------------------------------------------
    if inspector.has_table("player_name_history"):
        op.drop_table("player_name_history")

    if inspector.has_table("player_server_stats"):
        op.drop_table("player_server_stats")

    if inspector.has_table("player_group_members"):
        op.drop_table("player_group_members")

    if inspector.has_table("player_groups"):
        op.drop_table("player_groups")

    if inspector.has_table("player_moderation_events"):
        op.drop_table("player_moderation_events")

    if inspector.has_table("player_sessions"):
        op.drop_table("player_sessions")

    server_cols = {col["name"] for col in inspector.get_columns("servers")}
    server_indexes = {idx["name"] for idx in inspector.get_indexes("servers")}
    if "ix_servers_last_player_activity_at" in server_indexes:
        op.drop_index("ix_servers_last_player_activity_at", table_name="servers")
    if "last_player_activity_at" in server_cols:
        with op.batch_alter_table("servers") as batch:
            batch.drop_column("last_player_activity_at")

    player_cols = {col["name"] for col in inspector.get_columns("players")}
    player_indexes = {idx["name"] for idx in inspector.get_indexes("players")}
    player_fks = {
        fk["name"]: tuple(fk["constrained_columns"])
        for fk in inspector.get_foreign_keys("players")
        if fk.get("name")
    }
    with op.batch_alter_table("players", naming_convention=_NAMING_CONVENTION) as batch:
        for fk_name, cols in player_fks.items():
            if cols == ("user_id",):
                batch.drop_constraint(fk_name, type_="foreignkey")
        for idx_name in (
            "ix_players_last_server",
            "ix_players_last_seen_at",
            "ix_players_user_id",
            "ix_players_alias",
        ):
            if idx_name in player_indexes:
                batch.drop_index(idx_name)
        for col_name in (
            "custom",
            "last_server",
            "last_seen_at",
            "first_seen_at",
            "user_id",
            "notes",
            "alias",
        ):
            if col_name in player_cols:
                batch.drop_column(col_name)

    # ------------------------------------------------------------------
    # 3. Drop marketplace tables, registration permissions, account_permissions
    # ------------------------------------------------------------------
    if inspector.has_table("marketplace_installations"):
        op.drop_table("marketplace_installations")
    if inspector.has_table("marketplace_sources"):
        op.drop_table("marketplace_sources")

    reg_cols = {col["name"] for col in inspector.get_columns("registration_tokens")}
    if "permissions" in reg_cols or "permission_mode" in reg_cols:
        with op.batch_alter_table("registration_tokens") as batch_op:
            if "permissions" in reg_cols:
                batch_op.drop_column("permissions")
            if "permission_mode" in reg_cols:
                batch_op.drop_column("permission_mode")

    if inspector.has_table("account_permissions"):
        op.drop_table("account_permissions")

    # ------------------------------------------------------------------
    # 4. Revert BigInteger widenings, indexes, FKs, column types, & legacy columns
    # ------------------------------------------------------------------
    for table_name, columns in reversed(_BIGINT_COLUMN_SPECS):
        with op.batch_alter_table(table_name) as batch_op:
            for col_name, nullable, srv_default in columns:
                batch_op.alter_column(
                    col_name,
                    existing_type=sa.BigInteger(),
                    type_=sa.Integer(),
                    existing_nullable=nullable,
                    existing_server_default=srv_default,
                )

    op.drop_index("ix_audit_logs_timestamp", table_name="audit_logs")
    op.drop_index(
        "ix_auth_security_events_timestamp", table_name="auth_security_events"
    )
    op.drop_index("ix_login_sessions_expires_at", table_name="login_sessions")

    audit_indexes = {idx["name"] for idx in inspector.get_indexes("audit_logs")}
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
        if "ix_audit_logs_user_id" in audit_indexes:
            batch_op.drop_index("ix_audit_logs_user_id")
        batch_op.create_foreign_key(
            "fk_audit_logs_user_id_users",
            "users",
            ["user_id"],
            ["id"],
        )

    ban_cols = {col["name"] for col in inspector.get_columns("server_bans")}
    ban_indexes = {idx["name"] for idx in inspector.get_indexes("server_bans")}
    ban_fk_names = [
        fk["name"] or "fk_server_bans_server_id_servers"
        for fk in inspector.get_foreign_keys("server_bans")
        if fk["constrained_columns"] == ["server_id"]
    ]
    ban_actor_fk_names = [
        fk["name"] or "fk_server_bans_banned_by_user_id_users"
        for fk in inspector.get_foreign_keys("server_bans")
        if fk["constrained_columns"] == ["banned_by_user_id"]
    ]
    with op.batch_alter_table(
        "server_bans", naming_convention=_NAMING_CONVENTION
    ) as batch_op:
        batch_op.drop_constraint("uq_server_bans_server_xuid", type_="unique")
        for fk_name in ban_actor_fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        for idx_name in (
            "ix_server_bans_unban_schedule_id",
            "ix_server_bans_banned_by_user_id",
            "ix_server_bans_expires_at",
        ):
            if idx_name in ban_indexes:
                batch_op.drop_index(idx_name)
        for col_name in ("unban_schedule_id", "banned_by_user_id", "expires_at"):
            if col_name in ban_cols:
                batch_op.drop_column(col_name)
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
