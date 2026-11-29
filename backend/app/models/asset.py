from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class ContentAsset(Base):
    """Versioned content asset with integrity and provenance metadata."""

    __tablename__ = "content_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("content_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Monotonic per-task revision; a re-upload of the same kind creates a new
    # row with revision+1 instead of mutating an approved record.
    revision: Mapped[int] = mapped_column(default=1, nullable=False)
    # Workflow execution that produced this asset (NULL for human uploads).
    producer_execution_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    # Content revision this asset was produced from (NULL when unknown).
    content_revision_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # image|cover|audio|video
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    width: Mapped[int | None] = mapped_column(nullable=True)
    height: Mapped[int | None] = mapped_column(nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(nullable=True)
    audio_present: Mapped[bool | None] = mapped_column(nullable=True)
    # uploaded|generated; generation provider is recorded in ai_metadata.
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    # active|superseded|deleted
    lifecycle: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    license_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ai_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    validation: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False
    )  # pending|approved|rejected
    # sha256 + review decision at approval time, so re-reviewing a changed file
    # cannot silently reuse an earlier decision.
    reviewed_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_mock: Mapped[bool] = mapped_column(default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
