"""Drop unused legacy_server column from schedules table.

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


def downgrade():
    with op.batch_alter_table("schedules") as batch_op:
        batch_op.add_column(sa.Column("legacy_server", sa.String(160), nullable=True))
