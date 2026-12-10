"""Drop unused schedules.legacy_server, users.last_seen, and plugins.description columns.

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


def downgrade():
    with op.batch_alter_table("plugins") as batch_op:
        batch_op.add_column(sa.Column("description", sa.Text(), nullable=True))
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("last_seen", sa.DateTime(), nullable=True))
    with op.batch_alter_table("schedules") as batch_op:
        batch_op.add_column(sa.Column("legacy_server", sa.String(160), nullable=True))
