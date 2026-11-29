"""Local publish runner registration and verified capability bindings.

The runner runs on the creator's desktop. The server stores only a hashed
runner token, account aliases and the capabilities the runner has actually
verified; browser cookies/passwords never leave the desktop.
"""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class LocalPublishRunner(Base):
    __tablename__ = "local_publish_runners"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_local_runner_workspace_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # active|revoked
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # [{"platform","content_kind","external_account_id","verified_at","evidence"}]
    capabilities: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
