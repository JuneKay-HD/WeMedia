from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class TaskReview(Base):
    __tablename__ = "task_reviews"
    __table_args__ = (
        Index("uq_task_review_idempotency", "task_id", "idempotency_key", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("content_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # text|shots|video|audio|final (legacy rows use text|media).
    stage: Mapped[str] = mapped_column(String(20), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Human actor and the exact revision the decision applied to.
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    content_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("content_revisions.id", ondelete="SET NULL"), nullable=True
    )
    # Per-shot gate metadata. ``object_hash`` freezes exactly which asset was
    # approved, so an old approval can never approve a regenerated asset.
    shot_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    object_kind: Mapped[str | None] = mapped_column(String(30), nullable=True)
    object_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
