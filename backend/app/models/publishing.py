from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class PlatformAccount(Base):
    __tablename__ = "platform_accounts"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "platform", "external_account_id", name="uq_accounts_ws_platform_ext"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(200), nullable=False)
    nickname: Mapped[str] = mapped_column(String(200), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(30), nullable=False)  # oauth|manual|signature
    encrypted_credentials: Mapped[str | None] = mapped_column(String(4000), nullable=True)
    credentials_key_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # active|expired|revoked
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class ContentVariant(Base):
    """Frozen, platform-specific rendering of a task's content.

    Once approved, a variant revision is immutable; edits create a new row
    with a higher revision number instead of mutating the approved payload.
    """

    __tablename__ = "content_variants"
    __table_args__ = (
        UniqueConstraint(
            "task_id", "platform", "content_kind", "revision", name="uq_variant_revision"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("content_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    content_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    asset_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # draft|frozen
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PublishApproval(Base):
    """Binds an exact frozen variant revision to an account and publish spec."""

    __tablename__ = "publish_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    variant_id: Mapped[str] = mapped_column(
        ForeignKey("content_variants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        ForeignKey("platform_accounts.id", ondelete="CASCADE"), nullable=False
    )
    # Full authorization payload hash: variant revision + asset hashes +
    # visibility + AI disclosure + schedule. Any change requires a new approval.
    approval_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    visibility: Mapped[str] = mapped_column(String(20), default="public", nullable=False)
    ai_disclosure: Mapped[bool] = mapped_column(default=False, nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    schedule_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_by: Mapped[str] = mapped_column(String(36), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # active|superseded|revoked
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
