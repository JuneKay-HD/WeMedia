"""Scheduler leadership and process heartbeats."""

import sqlalchemy as sa
from alembic import op

revision = "0013_runtime_leases"
down_revision = "0012_metric_comparability"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "runtime_leases",
        sa.Column("name", sa.String(150), primary_key=True),
        sa.Column("owner", sa.String(150), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("runtime_leases")
