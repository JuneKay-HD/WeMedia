"""Baseline the pre-publishing schema and add content_kind.

The MVP created tables with create_all plus a few SQLite ALTER statements, so
existing databases have no alembic_version table. This revision is therefore
idempotent: it creates the legacy tables only when missing and only adds
columns that are absent. Fresh databases and legacy databases both end at the
same schema after ``alembic upgrade head``.

Revision ID: 0001_legacy_baseline
Revises:
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0001_legacy_baseline"
down_revision = None
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _existing_tables() -> set[str]:
    return set(_inspector().get_table_names())


def _existing_columns(table: str) -> set[str]:
    return {column["name"] for column in _inspector().get_columns(table)}


def upgrade() -> None:
    tables = _existing_tables()

    if "content_tasks" not in tables:
        op.create_table(
            "content_tasks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("topic", sa.String(500), nullable=False),
            sa.Column("target_platforms", sa.JSON(), nullable=False),
            sa.Column("duration_seconds", sa.Integer(), nullable=False),
            sa.Column("target_length", sa.Integer(), nullable=False),
            sa.Column("style", sa.String(100), nullable=True),
            sa.Column("status", sa.String(50), nullable=False),
            sa.Column("current_node", sa.String(50), nullable=True),
            sa.Column("plan", sa.JSON(), nullable=True),
            sa.Column("retrieved_context", sa.JSON(), nullable=True),
            sa.Column("content", sa.JSON(), nullable=True),
            sa.Column("audio_asset", sa.JSON(), nullable=True),
            sa.Column("video_asset", sa.JSON(), nullable=True),
            sa.Column("errors", sa.JSON(), nullable=False),
            sa.Column("review_decision", sa.String(20), nullable=True),
            sa.Column("review_comment", sa.Text(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_content_tasks_status", "content_tasks", ["status"])

    if "task_reviews" not in tables:
        op.create_table(
            "task_reviews",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("stage", sa.String(20), nullable=False),
            sa.Column("decision", sa.String(20), nullable=False),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("content_hash", sa.String(64), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_task_reviews_task_id", "task_reviews", ["task_id"])

    if "knowledge_chunks" not in tables:
        # Column list mirrors app.models.knowledge.KnowledgeChunk.
        op.create_table(
            "knowledge_chunks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("document_id", sa.String(36), nullable=False),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("source", sa.String(1000), nullable=False),
            sa.Column("chunk_index", sa.Integer(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("embedding", sa.JSON(), nullable=False),
            sa.Column("embedding_model", sa.String(200), nullable=False),
            sa.Column("document_metadata", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_knowledge_chunks_document_id", "knowledge_chunks", ["document_id"])
        op.create_index("ix_knowledge_chunks_source", "knowledge_chunks", ["source"])
        op.create_index(
            "ix_knowledge_chunks_embedding_model", "knowledge_chunks", ["embedding_model"]
        )

    # Fill gaps left by the old create_all + hand-written ALTER approach.
    task_columns = _existing_columns("content_tasks")
    if "target_length" not in task_columns:
        op.add_column(
            "content_tasks",
            sa.Column("target_length", sa.Integer(), nullable=False, server_default="800"),
        )
    for artifact_column in ("audio_asset", "video_asset"):
        if artifact_column not in task_columns:
            op.add_column("content_tasks", sa.Column(artifact_column, sa.JSON(), nullable=True))
    if "content_kind" not in task_columns:
        op.add_column(
            "content_tasks",
            sa.Column(
                "content_kind",
                sa.String(20),
                nullable=False,
                server_default="short_video",
            ),
        )


def downgrade() -> None:
    # Only the additive column is removed; the legacy tables are kept so a
    # downgrade never destroys pre-migration user data.
    if "content_kind" in _existing_columns("content_tasks"):
        op.drop_column("content_tasks", "content_kind")
