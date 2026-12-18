"""Stable 4.0 schema baseline.

Revision ID: e4d63b721a90
Revises:
Create Date: 2026-12-17 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4d63b721a90"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "players",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("player_name", sa.String(length=80), nullable=True),
        sa.Column("xuid", sa.String(length=20), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_players_id"), "players", ["id"], unique=False)
    op.create_index(
        op.f("ix_players_player_name"), "players", ["player_name"], unique=True
    )
    op.create_index(op.f("ix_players_xuid"), "players", ["xuid"], unique=True)

    op.create_table(
        "plugins",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plugin_name", sa.String(length=255), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column("version", sa.String(length=50), nullable=True),
        sa.Column("author", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_plugins_id"), "plugins", ["id"], unique=False)
    op.create_index(
        op.f("ix_plugins_plugin_name"), "plugins", ["plugin_name"], unique=True
    )

    op.create_table(
        "plugin_settings",
        sa.Column("plugin_name", sa.String(length=255), primary_key=True),
        sa.Column("settings", sa.JSON(), nullable=False),
    )

    op.create_table(
        "registration_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=50), nullable=True),
        sa.Column("expires", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_registration_tokens_id"), "registration_tokens", ["id"], unique=False
    )
    op.create_index(
        op.f("ix_registration_tokens_token"),
        "registration_tokens",
        ["token"],
        unique=True,
    )

    op.create_table(
        "servers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("server_name", sa.String(length=255), nullable=True),
        sa.Column(
            "installed_version",
            sa.String(length=50),
            nullable=True,
            server_default="UNKNOWN",
        ),
        sa.Column(
            "status",
            sa.String(length=50),
            nullable=True,
            server_default="UNKNOWN",
        ),
        sa.Column("autoupdate", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column("autostart", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column(
            "target_version",
            sa.String(length=50),
            nullable=True,
            server_default="UNKNOWN",
        ),
        sa.Column("custom", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_servers_id"), "servers", ["id"], unique=False)
    op.create_index(
        op.f("ix_servers_server_name"), "servers", ["server_name"], unique=True
    )

    op.create_table(
        "server_bans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("server_id", sa.Integer(), nullable=True),
        sa.Column("player_name", sa.String(length=80), nullable=True),
        sa.Column("xuid", sa.String(length=20), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("banned_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["server_id"],
            ["servers.id"],
            name="fk_server_bans_server_id_servers",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_server_bans_id"), "server_bans", ["id"], unique=False)
    op.create_index(
        op.f("ix_server_bans_player_name"), "server_bans", ["player_name"], unique=False
    )
    op.create_index(
        op.f("ix_server_bans_server_id"), "server_bans", ["server_id"], unique=False
    )
    op.create_index(op.f("ix_server_bans_xuid"), "server_bans", ["xuid"], unique=False)

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=80), nullable=True),
        sa.Column("hashed_password", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=50), nullable=True),
        sa.Column("last_seen", sa.DateTime(), nullable=True),
        sa.Column("theme", sa.String(length=50), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_id"), "users", ["id"], unique=False)
    op.create_index(op.f("ix_users_username"), "users", ["username"], unique=True)

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=255), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_audit_logs_user_id_users",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_logs_id"), "audit_logs", ["id"], unique=False)

    op.create_table(
        "settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=True),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_settings_id"), "settings", ["id"], unique=False)
    op.create_index(op.f("ix_settings_key"), "settings", ["key"], unique=False)

    op.create_table(
        "diagnostic_history",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("instance_id", sa.String(length=32), nullable=False),
        sa.Column("timestamp", sa.Float(), nullable=False),
        sa.Column("subsystem", sa.String(length=80), nullable=False),
        sa.Column("correlation_id", sa.String(length=160), nullable=True),
        sa.Column("owner", sa.String(length=160), nullable=True),
        sa.Column("code", sa.String(length=80), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("operation_id", sa.String(length=160), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
    )
    for field in (
        "instance_id",
        "timestamp",
        "subsystem",
        "correlation_id",
        "owner",
        "code",
        "outcome",
        "operation_id",
    ):
        op.create_index(f"ix_diagnostic_history_{field}", "diagnostic_history", [field])
    op.create_index(
        "ix_diagnostic_history_instance_time",
        "diagnostic_history",
        ["instance_id", "timestamp", "id"],
    )


def downgrade() -> None:
    op.drop_table("diagnostic_history")
    op.drop_table("settings")
    op.drop_table("audit_logs")
    op.drop_table("server_bans")
    op.drop_table("servers")
    op.drop_table("users")
    op.drop_table("registration_tokens")
    op.drop_table("plugin_settings")
    op.drop_table("plugins")
    op.drop_table("players")
