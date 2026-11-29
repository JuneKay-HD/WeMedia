"""Five-stage review gates and per-task RAG knowledge snapshots.

Revision ID: 0014_review_gates
Revises: 0013_runtime_leases
Create Date: 2026-11-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_review_gates"
down_revision = "0013_runtime_leases"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    tables = _tables()

    task_columns = _columns("content_tasks")
    if "shots" not in task_columns:
        op.add_column("content_tasks", sa.Column("shots", sa.JSON(), nullable=True))
    if "video_source_asset" not in task_columns:
        op.add_column(
            "content_tasks", sa.Column("video_source_asset", sa.JSON(), nullable=True)
        )

    review_columns = _columns("task_reviews")
    for name, column in (
        ("shot_id", sa.Column("shot_id", sa.String(50), nullable=True)),
        ("object_kind", sa.Column("object_kind", sa.String(30), nullable=True)),
        ("object_hash", sa.Column("object_hash", sa.String(64), nullable=True)),
        (
            "idempotency_key",
            sa.Column("idempotency_key", sa.String(80), nullable=True),
        ),
    ):
        if name not in review_columns:
            op.add_column("task_reviews", column)
    if "uq_task_review_idempotency" not in _indexes("task_reviews"):
        op.create_index(
            "uq_task_review_idempotency",
            "task_reviews",
            ["task_id", "idempotency_key"],
            unique=True,
        )

    if "task_knowledge_snapshots" not in tables:
        op.create_table(
            "task_knowledge_snapshots",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("retrieval_revision", sa.Integer(), nullable=False),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("queries", sa.JSON(), nullable=False),
            sa.Column("hits", sa.JSON(), nullable=False),
            sa.Column("is_empty", sa.Boolean(), nullable=False),
            sa.Column("embedding_model", sa.String(200), nullable=True),
            sa.Column("index_id", sa.String(36), nullable=True),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("summary_generated", sa.Boolean(), nullable=False),
            sa.Column("origin_task_id", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id",
                "task_id",
                "retrieval_revision",
                name="uq_task_knowledge_snapshot_revision",
            ),
        )
        op.create_index(
            "ix_task_knowledge_snapshots_workspace_id",
            "task_knowledge_snapshots",
            ["workspace_id"],
        )
        op.create_index(
            "ix_task_knowledge_snapshots_task_id",
            "task_knowledge_snapshots",
            ["task_id"],
        )


def downgrade() -> None:
    tables = _tables()

    if "task_knowledge_snapshots" in tables:
        op.drop_table("task_knowledge_snapshots")

    if "task_reviews" in _tables():
        if "uq_task_review_idempotency" in _indexes("task_reviews"):
            op.drop_index("uq_task_review_idempotency", table_name="task_reviews")
        for name in ("idempotency_key", "object_hash", "object_kind", "shot_id"):
            if name in _columns("task_reviews"):
                op.drop_column("task_reviews", name)

    if "content_tasks" in _tables():
        for name in ("video_source_asset", "shots"):
            if name in _columns("content_tasks"):
                op.drop_column("content_tasks", name)
