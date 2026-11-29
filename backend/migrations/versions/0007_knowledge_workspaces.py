"""Workspace isolation for the knowledge base.

Adds ``knowledge_documents`` and ``embedding_indexes`` tables and backfills
workspace identity on ``knowledge_chunks``. Rows without a known workspace
remain NULL and are quarantined (not searchable) by the repository.

Revision ID: 0007_knowledge_workspaces
Revises: 0006_analytics_insights
Create Date: 2026-11-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_knowledge_workspaces"
down_revision = "0006_analytics_insights"
branch_labels = None
depends_on = None

DEFAULT_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    tables = _tables()

    if "knowledge_documents" not in tables:
        op.create_table(
            "knowledge_documents",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=True),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("source", sa.String(1000), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id", "source", name="uq_knowledge_doc_workspace_source"
            ),
        )
        op.create_index(
            "ix_knowledge_documents_workspace_id", "knowledge_documents", ["workspace_id"]
        )

    if "embedding_indexes" not in tables:
        op.create_table(
            "embedding_indexes",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("provider", sa.String(50), nullable=False),
            sa.Column("model", sa.String(200), nullable=False),
            sa.Column("dimension", sa.Integer(), nullable=False),
            sa.Column("chunking_version", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id",
                "provider",
                "model",
                "dimension",
                "chunking_version",
                name="uq_embedding_index_identity",
            ),
        )
        op.create_index(
            "ix_embedding_indexes_workspace_id", "embedding_indexes", ["workspace_id"]
        )

    if "knowledge_chunks" in tables:
        columns = _columns("knowledge_chunks")
        if "workspace_id" not in columns:
            op.add_column("knowledge_chunks", sa.Column("workspace_id", sa.String(36), nullable=True))
        if "index_id" not in columns:
            op.add_column("knowledge_chunks", sa.Column("index_id", sa.String(36), nullable=True))
        op.create_index(
            "ix_knowledge_chunks_workspace_id", "knowledge_chunks", ["workspace_id"]
        )
        op.create_index("ix_knowledge_chunks_index_id", "knowledge_chunks", ["index_id"])


def downgrade() -> None:
    tables = _tables()

    if "knowledge_chunks" in tables:
        columns = _columns("knowledge_chunks")
        for index in ("ix_knowledge_chunks_index_id", "ix_knowledge_chunks_workspace_id"):
            try:
                op.drop_index(index, table_name="knowledge_chunks")
            except Exception:  # pragma: no cover - best-effort downgrade
                pass
        if "index_id" in columns:
            op.drop_column("knowledge_chunks", "index_id")
        if "workspace_id" in columns:
            op.drop_column("knowledge_chunks", "workspace_id")

    for table in ("embedding_indexes", "knowledge_documents"):
        if table in tables:
            op.drop_table(table)
