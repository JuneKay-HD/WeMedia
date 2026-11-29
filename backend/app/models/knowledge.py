from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "source", name="uq_knowledge_doc_workspace_source"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # NULL means the document predates workspace isolation and is quarantined.
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class EmbeddingIndex(Base):
    __tablename__ = "embedding_indexes"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "provider",
            "model",
            "dimension",
            "chunking_version",
            name="uq_embedding_index_identity",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    chunking_version: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class TaskKnowledgeSnapshot(Base):
    """Read-only RAG evidence captured for one task retrieval.

    Snapshots are deliberately separate from the global embedding index: the
    worker must never re-embed a task's own recall results back into the index
    (that would cause recursive, duplicated retrieval). Each retry appends a
    new ``retrieval_revision``; the previous revision stays as history.
    """

    __tablename__ = "task_knowledge_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "task_id",
            "retrieval_revision",
            name="uq_task_knowledge_snapshot_revision",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("content_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    retrieval_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    # The visible title of a task snapshot is the task id; keep a human label too.
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    queries: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    hits: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    # Empty recall is a real fact and is recorded as an empty snapshot.
    is_empty: Mapped[bool] = mapped_column(default=False, nullable=False)
    embedding_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    index_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Optional generated summary. Original hit content is never rewritten.
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_generated: Mapped[bool] = mapped_column(default=False, nullable=False)
    origin_task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # NULL means the chunk predates workspace isolation and is quarantined.
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    index_id: Mapped[str | None] = mapped_column(
        ForeignKey("embedding_indexes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source: Mapped[str] = mapped_column(String(1000), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    document_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
