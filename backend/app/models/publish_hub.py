"""Publishing hub: plans, jobs, attempts, published posts and the outbox.

State machine lives in ``services/publishing/jobs.py``; these models only
persist facts. Nothing here is written by an agent — every mutation goes
through the deterministic service layer.
"""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


JOB_STATUSES = {
    "DRAFT",
    "BLOCKED",
    "APPROVED",
    "SCHEDULED",
    "QUEUED",
    "VALIDATING",
    "UPLOADING",
    "SUBMITTING",
    "SUBMITTED",
    "PROCESSING",
    "PUBLISHED",
    "RETRY_WAIT",
    "RECONCILING",
    "NEEDS_MANUAL_ACTION",
    "MANUAL_REPORTED",
    "AUTH_REQUIRED",
    "FAILED",
    "REJECTED",
    "CANCELLED",
    "SIMULATED",
}


class PublishPlan(Base):
    """One confirmed batch of platform targets for a task."""

    __tablename__ = "publish_plans"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "idempotency_key", name="uq_publish_plan_idempotency"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("content_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    # Fingerprint of the requested target spec; same key with a different
    # fingerprint is a 409 conflict.
    spec_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False)
    # dry_run plans never dispatch jobs.
    dry_run: Mapped[bool] = mapped_column(default=False, nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PublishJob(Base):
    """One platform/account/variant publish unit with its own lifecycle."""

    __tablename__ = "publish_jobs"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "variant_id", "publish_action", name="uq_publish_job_target"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("publish_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    variant_id: Mapped[str] = mapped_column(
        ForeignKey("content_variants.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[str] = mapped_column(
        ForeignKey("platform_accounts.id", ondelete="CASCADE"), nullable=False
    )
    approval_id: Mapped[str | None] = mapped_column(
        ForeignKey("publish_approvals.id", ondelete="SET NULL"), nullable=True
    )
    publish_action: Mapped[str] = mapped_column(String(30), default="publish")
    # server|local_browser|assisted|mock(historical only, never executable)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="APPROVED", nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    external_post_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    blocked_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class PublishAttempt(Base):
    """Append-only attempt log: request digest + masked receipt."""

    __tablename__ = "publish_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_no", name="uq_publish_attempt_no"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("publish_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_no: Mapped[int] = mapped_column(nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    receipt: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PublishedPost(Base):
    """A confirmed external post (or a manually reported one).

    ``account_id + external_post_id`` is the idempotency key: server sync
    confirmation, webhook reconciliation and manual reports all write through
    the same upsert service, and ``source`` records the evidence level.
    """

    __tablename__ = "published_posts"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "external_post_id", name="uq_published_post_external"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("publish_jobs.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[str] = mapped_column(
        ForeignKey("platform_accounts.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    external_post_id: Mapped[str] = mapped_column(String(200), nullable=False)
    external_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # server|webhook|local_runner|manual_report
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class WebhookReceipt(Base):
    """Deduplication ledger for signed platform webhooks.

    ``platform + account + remote_event_id`` is unique; a duplicate is
    acknowledged without re-applying the event.
    """

    __tablename__ = "webhook_receipts"
    __table_args__ = (
        UniqueConstraint(
            "platform", "account_id", "remote_event_id", name="uq_webhook_receipt"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    job_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    remote_event_id: Mapped[str] = mapped_column(String(100), nullable=False)
    remote_status: Mapped[str] = mapped_column(String(30), nullable=False)
    applied: Mapped[bool] = mapped_column(default=False, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class OutboxEvent(Base):
    """Transactional outbox: written with job changes, dispatched at least once."""

    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False
    )  # pending|leased|dispatched|failed
    attempts: Mapped[int] = mapped_column(default=0, nullable=False)
    # Delivery lease fencing and retry scheduling.
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class InboxReceipt(Base):
    """Consumer-side receipt for delivered messages.

    ``consumer + event_id`` is unique. A receipt means the consumer *accepted*
    the message; it is deliberately not the same fact as business completion,
    so lease recovery still runs even when a receipt exists.
    """

    __tablename__ = "inbox_receipts"
    __table_args__ = (
        UniqueConstraint("consumer", "event_id", name="uq_inbox_receipt"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    consumer: Mapped[str] = mapped_column(String(100), nullable=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
