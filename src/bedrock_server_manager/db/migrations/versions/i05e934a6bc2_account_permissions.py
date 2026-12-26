"""Add account_permissions, invitation permissions, and marketplace tables.

Revision ID: i05e934a6bc2
Revises: h94d823f5ab1
"""

import sqlalchemy as sa
from alembic import op

revision = "i05e934a6bc2"
down_revision = "h94d823f5ab1"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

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


def downgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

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
