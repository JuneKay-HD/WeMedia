"""Local publish runner registration and verified capability bindings.

Revision ID: 0015_local_runners
Revises: 0014_review_gates
Create Date: 2026-11-13
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_local_runners"
down_revision = "0014_review_gates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "local_publish_runners" not in tables:
        op.create_table(
            "local_publish_runners",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("capabilities", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint(
                "workspace_id", "name", name="uq_local_runner_workspace_name"
            ),
        )
        op.create_index(
            "ix_local_publish_runners_workspace_id",
            "local_publish_runners",
            ["workspace_id"],
        )


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "local_publish_runners" in tables:
        op.drop_table("local_publish_runners")
