"""Add player metadata, user linking, activity timestamps, and custom data.

Revision ID: k27a156c8de4
Revises: i05e934a6bc2
"""

import sqlalchemy as sa
from alembic import op

revision = "k27a156c8de4"
down_revision = "i05e934a6bc2"
branch_labels = None
depends_on = None

_NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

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


def downgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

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
        for idx_name in (
            "ix_players_last_server",
            "ix_players_last_seen_at",
            "ix_players_user_id",
            "ix_players_alias",
        ):
            if idx_name in player_indexes:
                batch.drop_index(idx_name)
        for fk_name, cols in player_fks.items():
            if cols == ("user_id",):
                batch.drop_constraint(fk_name, type_="foreignkey")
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
