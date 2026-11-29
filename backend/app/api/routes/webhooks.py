"""Signed platform webhooks.

Unauthenticated but HMAC-signed (``X-Signature: sha256=<hex>`` over the raw
body with APP_WEBHOOK_SECRET). Events carry ``event_id`` (deduped),
``job_id``, ``status`` and ``occurred_at`` (stale events rejected; events
older than the job's current state never regress it).

Deduplication is recorded in ``webhook_receipts`` keyed by
platform + account + remote_event_id; concurrent and out-of-order duplicates
are acknowledged without re-applying. The ``PublishedPost`` fact is written
through the unified service so webhook and manual evidence agree.

Generic envelope for adapters that support webhooks; platform-specific
signature schemes get their own verifier when activated (Phase C).
"""

import hashlib
import hmac
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models.publish_hub import OutboxEvent, PublishJob, WebhookReceipt
from app.models.publishing import PlatformAccount
from app.services.publishing.jobs import JobError, JobService
from app.services.publishing.reconciliation import PublishedPostService

router = APIRouter()

ALLOWED_REMOTE_STATUSES = {"PUBLISHED", "REJECTED", "PROCESSING"}
# Events that arrived for an already-terminal/newer state are acknowledged
# but ignored, never regressing the job.
FINAL_STATUSES = {
    "PUBLISHED", "SIMULATED", "MANUAL_REPORTED", "FAILED", "REJECTED", "CANCELLED"
}


class WebhookEvent(BaseModel):
    event_id: str = Field(min_length=1, max_length=100)
    job_id: str = Field(min_length=1, max_length=36)
    status: str
    occurred_at: datetime
    external_post_id: str | None = Field(default=None, max_length=200)


def _verify_signature(secret: str, body: bytes, signature: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/platform-webhooks/{platform}")
async def receive_webhook(
    platform: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    if not settings.app_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhooks are not configured (APP_WEBHOOK_SECRET missing)",
        )
    body = await request.body()
    signature = request.headers.get("X-Signature", "")
    if not signature or not _verify_signature(settings.app_webhook_secret, body, signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature"
        )

    try:
        event = WebhookEvent.model_validate_json(body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid event envelope"
        ) from exc

    if event.status not in ALLOWED_REMOTE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported remote status"
        )

    now = datetime.now(UTC)
    occurred = (
        event.occurred_at
        if event.occurred_at.tzinfo
        else event.occurred_at.replace(tzinfo=UTC)
    )
    if abs((now - occurred).total_seconds()) > settings.app_webhook_tolerance_seconds:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Event outside tolerance window"
        )

    job = session.get(PublishJob, event.job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown job")
    account = session.get(PlatformAccount, job.account_id)
    if account is None or account.platform != platform:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Platform does not match job"
        )

    # Dedup keyed by platform + account + remote_event_id, checked before any
    # payload validation or business mutation so a duplicate replay — even one
    # with a slightly different envelope — is acknowledged as such.
    duplicate = session.scalar(
        select(WebhookReceipt).where(
            WebhookReceipt.platform == platform,
            WebhookReceipt.account_id == job.account_id,
            WebhookReceipt.remote_event_id == event.event_id,
        )
    )
    if duplicate is not None:
        return {"accepted": True, "duplicate": True}

    if event.status == "PUBLISHED" and not event.external_post_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="external_post_id is required for PUBLISHED",
        )

    applied = False
    if job.status not in FINAL_STATUSES and job.status != event.status:
        service = JobService(session)
        try:
            if event.status == "PUBLISHED":
                service.mark_published_by_evidence(
                    job,
                    external_post_id=event.external_post_id,
                    source="webhook",
                )
            else:
                service.transition(job, event.status)
            applied = True
        except JobError:
            # Out-of-order or illegal transition: acknowledge without applying.
            pass
    elif event.status == "PUBLISHED" and job.status in {"PUBLISHED", "MANUAL_REPORTED"}:
        # Already-published jobs still refresh the unified post fact idempotently.
        PublishedPostService(session).upsert(
            workspace_id=job.workspace_id,
            account_id=job.account_id,
            platform=platform,
            external_post_id=event.external_post_id,
            source="webhook",
            job_id=job.id,
            variant_id=job.variant_id,
            published_at=occurred,
        )

    # Durably record the receipt before committing the business change; the
    # unique platform+account+remote_event_id is the dedup key.
    session.add(
        WebhookReceipt(
            id="webhook:" + hashlib.sha256(event.event_id.encode()).hexdigest()[:28],
            platform=platform,
            account_id=job.account_id,
            job_id=job.id,
            remote_event_id=event.event_id,
            remote_status=event.status,
            applied=applied,
            received_at=now,
        )
    )
    # Fixed-length receipt id also keeps arbitrarily long external ids safe.
    receipt_outbox_id = "webhook:" + hashlib.sha256(event.event_id.encode()).hexdigest()[:56]
    session.add(
        OutboxEvent(
            id=str(uuid4()),
            event_id=receipt_outbox_id,
            workspace_id=job.workspace_id,
            event_type=f"webhook.{platform}.{event.status.lower()}",
            aggregate_id=job.id,
            payload=event.model_dump(mode="json"),
            status="dispatched",
            attempts=1,
            dispatched_at=now,
        )
    )
    try:
        session.commit()
    except IntegrityError:
        # A duplicate receipt raced in from a concurrent request: acknowledge.
        session.rollback()
        return {"accepted": True, "duplicate": True}
    return {"accepted": True, "duplicate": False, "applied": applied}
