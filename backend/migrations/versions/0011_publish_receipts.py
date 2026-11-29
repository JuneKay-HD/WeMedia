"""Publish job lease fencing, webhook receipts and scheduling indexes.

Revision ID: 0011_publish_receipts
Revises: 0010_outbox_delivery
Create Date: 2026-11-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0011_publish_receipts"
down_revision = "0010_outbox_delivery"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    job_columns = _columns("publish_jobs")
    if "lease_token" not in job_columns:
        op.add_column("publish_jobs", sa.Column("lease_token", sa.String(64), nullable=True))

    if "webhook_receipts" not in _tables():
        op.create_table(
            "webhook_receipts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("platform", sa.String(30), nullable=False),
            sa.Column("account_id", sa.String(36), nullable=False),
            sa.Column("job_id", sa.String(36), nullable=False),
            sa.Column("remote_event_id", sa.String(100), nullable=False),
            sa.Column("remote_status", sa.String(30), nullable=False),
            sa.Column("applied", sa.Boolean(), nullable=False),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "platform", "account_id", "remote_event_id", name="uq_webhook_receipt"
            ),
        )
        op.create_index("ix_webhook_receipts_account_id", "webhook_receipts", ["account_id"])
        op.create_index("ix_webhook_receipts_job_id", "webhook_receipts", ["job_id"])

    existing = _indexes("publish_jobs")
    if "ix_publish_jobs_status_scheduled" not in existing:
        op.create_index(
            "ix_publish_jobs_status_scheduled",
            "publish_jobs",
            ["status", "scheduled_at"],
        )
    if "ix_publish_jobs_status_next_attempt" not in existing:
        op.create_index(
            "ix_publish_jobs_status_next_attempt",
            "publish_jobs",
            ["status", "next_attempt_at"],
        )
    if "ix_publish_jobs_lease_expires" not in existing:
        op.create_index(
            "ix_publish_jobs_lease_expires",
            "publish_jobs",
            ["lease_expires_at"],
        )


def downgrade() -> None:
    indexes = _indexes("publish_jobs")
    for name in (
        "ix_publish_jobs_lease_expires",
        "ix_publish_jobs_status_next_attempt",
        "ix_publish_jobs_status_scheduled",
    ):
        if name in indexes:
            op.drop_index(name, table_name="publish_jobs")
    if "webhook_receipts" in _tables():
        op.drop_table("webhook_receipts")
    if "lease_token" in _columns("publish_jobs"):
        op.drop_column("publish_jobs", "lease_token")
