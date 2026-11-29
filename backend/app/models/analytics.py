"""Analytics models: metric snapshots, import batches, audience snapshots.

Invariants (enforced in services/analytics):
- Cumulative metrics keep the latest snapshot per (definition, window);
  values are never summed across overlapping windows.
- Missing values are NULL with an availability_reason; zero is a real value.
- Imports are idempotent by file hash; reverting soft-reverts only the
  derived snapshots of that batch and keeps the audit trail.
"""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class ImportBatch(Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        UniqueConstraint("workspace_id", "file_hash", name="uq_import_batch_file"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    # previewed|confirmed|reverted
    status: Mapped[str] = mapped_column(String(20), default="previewed", nullable=False)
    mapping: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    row_count: Mapped[int] = mapped_column(default=0, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_by: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "external_post_id",
            "metric",
            "window",
            "observed_at",
            "source",
            "definition_version",
            "unit",
            "value_kind",
            name="uq_metric_snapshot_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    external_post_id: Mapped[str] = mapped_column(String(200), nullable=False)
    # views|reads|likes|comments|shares|followers|completion_rate ...
    metric: Mapped[str] = mapped_column(String(50), nullable=False)
    # lifetime|1h|24h|7d ...
    window: Mapped[str] = mapped_column(String(20), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # api|import|manual
    definition_version: Mapped[str] = mapped_column(String(20), default="v1")
    platform: Mapped[str | None] = mapped_column(String(30), nullable=True)
    content_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    numerator: Mapped[float | None] = mapped_column(nullable=True)
    denominator: Mapped[float | None] = mapped_column(nullable=True)
    value: Mapped[float | None] = mapped_column(nullable=True)
    unit: Mapped[str] = mapped_column(String(20), default="count", nullable=False)
    # cumulative|instant|rate
    value_kind: Mapped[str] = mapped_column(String(20), default="cumulative", nullable=False)
    # missing_permission|no_traffic|not_applicable ...
    availability_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_correction: Mapped[bool] = mapped_column(default=False, nullable=False)
    reverted: Mapped[bool] = mapped_column(default=False, nullable=False)
    import_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True
    )


class AudienceSnapshot(Base):
    __tablename__ = "audience_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "external_post_id",
            "granularity",
            "observed_at",
            "source",
            name="uq_audience_snapshot_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # Empty string for account-level snapshots (not a personal identity join).
    external_post_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # followers|viewers|commenters
    granularity: Mapped[str] = mapped_column(String(20), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # api|import|manual
    # Aggregate distributions only: {"age": {"18-24": 0.3}, ...}
    demographics: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sample_size: Mapped[int | None] = mapped_column(nullable=True)
    availability_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
