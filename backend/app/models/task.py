from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class ContentTask(Base):
    __tablename__ = "content_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Set for every task once the workspace model exists; kept nullable so the
    # backfill migration can upgrade legacy rows before the app enforces it.
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    topic: Mapped[str] = mapped_column(String(500), nullable=False)
    target_platforms: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # Kept for compatibility with databases created by the initial video-oriented skeleton.
    duration_seconds: Mapped[int] = mapped_column(default=60, nullable=False)
    target_length: Mapped[int] = mapped_column(default=800, nullable=False)
    style: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Rows created before the publishing workflow are legacy short videos.
    content_kind: Mapped[str] = mapped_column(
        String(20), default="short_video", server_default="short_video", nullable=False
    )

    status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    current_node: Mapped[str | None] = mapped_column(String(50), nullable=True)
    plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    retrieved_context: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    content: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Per-shot media state: first-frame and clip records, prompts and timeline.
    # Persisted between review gates so a restart can resume without paid calls.
    shots: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    audio_asset: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Silent, concatenated picture track shown at the video-review gate.
    video_source_asset: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    video_asset: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    errors: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)

    # Current content revision; every mutation appends a ContentRevision row.
    content_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("content_revisions.id", ondelete="SET NULL"), nullable=True
    )
    # Optimistic concurrency: bumped on every state-changing write. Callers
    # pass their observed version; a stale write is rejected with 409.
    state_version: Mapped[int] = mapped_column(default=0, nullable=False)

    review_decision: Mapped[str | None] = mapped_column(String(20), nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
