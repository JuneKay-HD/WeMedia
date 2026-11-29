"""Outbox delivery fencing and consumer inbox receipts.

Revision ID: 0010_outbox_delivery
Revises: 0009_workflow_execution
Create Date: 2026-11-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_outbox_delivery"
down_revision = "0009_workflow_execution"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "inbox_receipts" not in _tables():
        op.create_table(
            "inbox_receipts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("consumer", sa.String(100), nullable=False),
            sa.Column("event_id", sa.String(64), nullable=False),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("consumer", "event_id", name="uq_inbox_receipt"),
        )
        op.create_index("ix_inbox_receipts_event_id", "inbox_receipts", ["event_id"])

    outbox_columns = _columns("outbox_events")
    if "lease_owner" not in outbox_columns:
        op.add_column("outbox_events", sa.Column("lease_owner", sa.String(100), nullable=True))
    if "lease_expires_at" not in outbox_columns:
        op.add_column(
            "outbox_events", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
    if "next_attempt_at" not in outbox_columns:
        op.add_column(
            "outbox_events", sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    outbox_columns = _columns("outbox_events")
    for name in ("next_attempt_at", "lease_expires_at", "lease_owner"):
        if name in outbox_columns:
            op.drop_column("outbox_events", name)
    if "inbox_receipts" in _tables():
        op.drop_table("inbox_receipts")
