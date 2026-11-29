"""Insight models: creator preferences, evidence-backed reports, feedback."""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class CreatorPreference(Base):
    """Explicit, user-authored preferences — kept separate from derived insights."""

    __tablename__ = "creator_preferences"
    __table_args__ = (
        UniqueConstraint("workspace_id", "key", name="uq_creator_preference_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(36), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class InsightReport(Base):
    """A generated report; suggestions carry evidence and adoption state."""

    __tablename__ = "insight_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ready", nullable=False)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    # Deterministic evidence package (metric refs, sample sizes, windows).
    evidence: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # [{"suggestion_id", "text", "evidence_refs", "sample_size", "window",
    #   "coverage", "limitations", "feedback": "pending|adopted|modified|rejected"}]
    suggestions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    data_sufficient: Mapped[bool] = mapped_column(default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
