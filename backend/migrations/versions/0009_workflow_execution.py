"""Execution ledger: content revisions, workflow runs, node executions.

Revision ID: 0009_workflow_execution
Revises: 0008_asset_revisions
Create Date: 2026-11-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_workflow_execution"
down_revision = "0008_asset_revisions"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    tables = _tables()

    if "content_revisions" not in tables:
        op.create_table(
            "content_revisions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("content", sa.JSON(), nullable=False),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("task_id", "revision", name="uq_content_revision_no"),
        )
        op.create_index(
            "ix_content_revisions_task_id", "content_revisions", ["task_id"]
        )

    if "workflow_execution" not in tables:
        op.create_table(
            "workflow_execution",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("stage", sa.String(20), nullable=False),
            sa.Column("generation", sa.Integer(), nullable=False),
            sa.Column("input_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("lease_owner", sa.String(100), nullable=True),
            sa.Column("lease_token", sa.String(64), nullable=True),
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("attempt_count", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancel_requested", sa.Boolean(), nullable=False),
            sa.Column("state_version", sa.Integer(), nullable=False),
            sa.Column("last_error", sa.String(1000), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "task_id", "stage", "input_hash", "generation", name="uq_workflow_run_identity"
            ),
        )
        op.create_index(
            "ix_workflow_execution_task_id", "workflow_execution", ["task_id"]
        )
        op.create_index(
            "ix_workflow_execution_status_next_attempt_at",
            "workflow_execution",
            ["status", "next_attempt_at"],
        )

    if "node_executions" not in tables:
        op.create_table(
            "node_executions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "run_id",
                sa.String(36),
                sa.ForeignKey("workflow_execution.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("node", sa.String(50), nullable=False),
            sa.Column("attempt_no", sa.Integer(), nullable=False),
            sa.Column("input_hash", sa.String(64), nullable=False),
            sa.Column("provider", sa.String(100), nullable=True),
            sa.Column("model", sa.String(200), nullable=True),
            sa.Column("parameters", sa.JSON(), nullable=False),
            sa.Column("remote_task_id", sa.String(200), nullable=True),
            sa.Column("request_digest", sa.String(64), nullable=True),
            sa.Column("result_ref", sa.String(1000), nullable=True),
            sa.Column("error", sa.String(1000), nullable=True),
            sa.Column("error_category", sa.String(30), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("run_id", "node", "attempt_no", name="uq_node_execution_attempt"),
        )
        op.create_index("ix_node_executions_run_id", "node_executions", ["run_id"])

    # content_tasks: current revision pointer + optimistic version.
    task_columns = _columns("content_tasks")
    if "content_revision_id" not in task_columns:
        op.add_column("content_tasks", sa.Column("content_revision_id", sa.String(36), nullable=True))
    if "state_version" not in task_columns:
        op.add_column(
            "content_tasks",
            sa.Column("state_version", sa.Integer(), nullable=False, server_default="0"),
        )

    review_columns = _columns("task_reviews")
    if "actor_id" not in review_columns:
        op.add_column("task_reviews", sa.Column("actor_id", sa.String(36), nullable=True))
    if "content_revision_id" not in review_columns:
        op.add_column(
            "task_reviews", sa.Column("content_revision_id", sa.String(36), nullable=True)
        )


def downgrade() -> None:
    tables = _tables()

    if "task_reviews" in tables:
        for name in ("content_revision_id", "actor_id"):
            if name in _columns("task_reviews"):
                op.drop_column("task_reviews", name)

    if "content_tasks" in tables:
        for name in ("state_version", "content_revision_id"):
            if name in _columns("content_tasks"):
                op.drop_column("content_tasks", name)

    for table in ("node_executions", "workflow_execution", "content_revisions"):
        if table in tables:
            op.drop_table(table)
