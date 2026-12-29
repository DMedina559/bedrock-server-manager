"""Add a durable commit marker for marketplace credential transactions."""

import sqlalchemy as sa
from alembic import op

revision = "i05e934a6bc2"
down_revision = "h94d823f5ab1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add a nullable marker without changing existing credentials."""
    op.add_column(
        "marketplace_sources",
        sa.Column("credential_revision", sa.String(32), nullable=True),
    )


def downgrade() -> None:
    """Remove the marker."""
    op.drop_column("marketplace_sources", "credential_revision")
