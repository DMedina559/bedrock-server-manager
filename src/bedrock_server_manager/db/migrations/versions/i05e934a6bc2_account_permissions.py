"""Add account_permissions table and invitation permission columns.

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


def downgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    reg_cols = {col["name"] for col in inspector.get_columns("registration_tokens")}
    if "permissions" in reg_cols or "permission_mode" in reg_cols:
        with op.batch_alter_table("registration_tokens") as batch_op:
            if "permissions" in reg_cols:
                batch_op.drop_column("permissions")
            if "permission_mode" in reg_cols:
                batch_op.drop_column("permission_mode")

    if inspector.has_table("account_permissions"):
        op.drop_table("account_permissions")
