"""Add player_sessions table for tracking per-player session history.

Revision ID: l38b267d9ef5
Revises: k27a156c8de4
"""

import sqlalchemy as sa
from alembic import op

revision = "l38b267d9ef5"
down_revision = "k27a156c8de4"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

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


def downgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    if inspector.has_table("player_sessions"):
        op.drop_table("player_sessions")
