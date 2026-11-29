"""Hide cancelled publish plans without removing their audit history.

Revision ID: 0016_plan_soft_delete
Revises: 0015_local_runners
"""

import sqlalchemy as sa
from alembic import op

revision = "0016_plan_soft_delete"
down_revision = "0015_local_runners"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("publish_plans", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("publish_plans", "deleted_at")
