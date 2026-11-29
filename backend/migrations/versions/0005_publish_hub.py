"""Publish hub: plans, jobs, attempts, published posts, outbox events.

Revision ID: 0005_publish_hub
Revises: 0004_variants_approvals_accounts
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_publish_hub"
down_revision = "0004_variants_approvals_accounts"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _existing_tables()

    if "publish_plans" not in tables:
        op.create_table(
            "publish_plans",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("idempotency_key", sa.String(200), nullable=False),
            sa.Column("spec_fingerprint", sa.String(64), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("dry_run", sa.Boolean(), nullable=False),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id", "idempotency_key", name="uq_publish_plan_idempotency"
            ),
        )
        op.create_index("ix_publish_plans_workspace_id", "publish_plans", ["workspace_id"])
        op.create_index("ix_publish_plans_task_id", "publish_plans", ["task_id"])

    if "publish_jobs" not in tables:
        op.create_table(
            "publish_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "plan_id",
                sa.String(36),
                sa.ForeignKey("publish_plans.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "variant_id",
                sa.String(36),
                sa.ForeignKey("content_variants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "account_id",
                sa.String(36),
                sa.ForeignKey("platform_accounts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "approval_id",
                sa.String(36),
                sa.ForeignKey("publish_approvals.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("publish_action", sa.String(30), nullable=False),
            sa.Column("mode", sa.String(20), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("lease_owner", sa.String(100), nullable=True),
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("attempt_count", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("external_post_id", sa.String(200), nullable=True),
            sa.Column("last_error", sa.String(1000), nullable=True),
            sa.Column("blocked_reason", sa.String(1000), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "account_id", "variant_id", "publish_action", name="uq_publish_job_target"
            ),
        )
        op.create_index("ix_publish_jobs_workspace_id", "publish_jobs", ["workspace_id"])
        op.create_index("ix_publish_jobs_plan_id", "publish_jobs", ["plan_id"])

    if "publish_attempts" not in tables:
        op.create_table(
            "publish_attempts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "job_id",
                sa.String(36),
                sa.ForeignKey("publish_jobs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("attempt_no", sa.Integer(), nullable=False),
            sa.Column("request_digest", sa.String(64), nullable=False),
            sa.Column("receipt", sa.JSON(), nullable=False),
            sa.Column("error", sa.String(1000), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("job_id", "attempt_no", name="uq_publish_attempt_no"),
        )
        op.create_index("ix_publish_attempts_job_id", "publish_attempts", ["job_id"])

    if "published_posts" not in tables:
        op.create_table(
            "published_posts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "job_id",
                sa.String(36),
                sa.ForeignKey("publish_jobs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "account_id",
                sa.String(36),
                sa.ForeignKey("platform_accounts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("variant_id", sa.String(36), nullable=True),
            sa.Column("platform", sa.String(30), nullable=False),
            sa.Column("external_post_id", sa.String(200), nullable=False),
            sa.Column("external_url", sa.String(1000), nullable=True),
            sa.Column("source", sa.String(20), nullable=False),
            sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "account_id", "external_post_id", name="uq_published_post_external"
            ),
        )
        op.create_index(
            "ix_published_posts_workspace_id", "published_posts", ["workspace_id"]
        )

    if "outbox_events" not in tables:
        op.create_table(
            "outbox_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("event_id", sa.String(64), unique=True, nullable=False),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("event_type", sa.String(50), nullable=False),
            sa.Column("aggregate_id", sa.String(36), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_outbox_events_workspace_id", "outbox_events", ["workspace_id"])
        op.create_index("ix_outbox_events_aggregate_id", "outbox_events", ["aggregate_id"])


def downgrade() -> None:
    tables = _existing_tables()
    for table in (
        "outbox_events",
        "published_posts",
        "publish_attempts",
        "publish_jobs",
        "publish_plans",
    ):
        if table in tables:
            op.drop_table(table)
