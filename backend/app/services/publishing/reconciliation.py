"""Publish reconciliation and the unified published-post fact service.

Every path that establishes "this account published this external post" —
server sync confirmation, webhook evidence, or a human manual report — goes
through :func:`upsert_published_post`. The ``account + external_post_id``
unique constraint makes the write idempotent, and ``source`` records the
evidence level (server / webhook / manual_report). A stronger later evidence
never downgrades an existing fact; a duplicate simply refreshes the URL and
published_at.

:func:`reconcile_job` recovers an ambiguous submission (SUBMITTING/SUBMITTED/
RECONCILING) by querying the platform only when the adapter implements a
query capability with a durable remote id. Without query support the job goes
to NEEDS_MANUAL_ACTION instead of blindly re-submitting.
"""

import logging
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.publish_hub import PublishAttempt, PublishedPost, PublishJob
from app.models.publishing import ContentVariant, PlatformAccount
from app.services.publishing.adapters import (
    JobContext,
    PublishAdapter,
    SubmitResult,
    UnactivatedServerAdapter,
)
from app.services.publishing.jobs import JobError, JobService

logger = logging.getLogger(__name__)


def _source_rank(source: str) -> int:
    return {
        "manual_report": 1,
        "local_runner": 2,
        "webhook": 3,
        "server": 4,
    }.get(source, 0)


class PublishedPostService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert(
        self,
        *,
        workspace_id: str,
        account_id: str,
        platform: str,
        external_post_id: str,
        source: str,
        job_id: str | None = None,
        variant_id: str | None = None,
        external_url: str | None = None,
        published_at: datetime | None = None,
    ) -> tuple[PublishedPost, bool]:
        """Insert or refresh a published-post fact; never regress its evidence.

        Returns ``(post, created)``. ``created`` is False when the account +
        external_post_id fact already existed (a duplicate report).
        """
        existing = self.session.scalar(
            select(PublishedPost).where(
                PublishedPost.account_id == account_id,
                PublishedPost.external_post_id == external_post_id,
            )
        )
        if existing is not None:
            existing.external_url = external_url or existing.external_url
            if published_at is not None and (
                existing.published_at is None
                or published_at > existing.published_at
            ):
                existing.published_at = published_at
            # Never downgrade a stronger evidence source.
            if _source_rank(source) > _source_rank(existing.source):
                existing.source = source
                existing.job_id = job_id or existing.job_id
                existing.variant_id = variant_id or existing.variant_id
            self.session.flush()
            return existing, False

        post = PublishedPost(
            id=str(uuid4()),
            workspace_id=workspace_id,
            job_id=job_id,
            account_id=account_id,
            variant_id=variant_id,
            platform=platform,
            external_post_id=external_post_id,
            external_url=external_url,
            source=source,
            published_at=published_at,
        )
        self.session.add(post)
        self.session.flush()
        return post, True


def _latest_submitted_attempt(session: Session, job_id: str) -> PublishAttempt | None:
    return session.scalar(
        select(PublishAttempt)
        .where(PublishAttempt.job_id == job_id)
        .order_by(PublishAttempt.attempt_no.desc())
    )


class ReconciliationService:
    def __init__(self, session: Session, owner: str = "reconciler") -> None:
        self.session = session
        self.jobs = JobService(session, owner=owner)
        self.posts = PublishedPostService(session)

    def reconcile_job(self, job: PublishJob) -> PublishJob:
        """Recover an ambiguous submission by querying, never by re-submitting."""
        if job.status not in {"SUBMITTING", "SUBMITTED", "RECONCILING"}:
            raise JobError("not_reconcilable", f"Job is {job.status}, not reconcilable")

        adapter = _adapter_for(job.mode)
        if adapter is None or not _has_query(adapter):
            return self.jobs.transition(
                job,
                "NEEDS_MANUAL_ACTION",
                error="no query capability; manual verification required",
            )

        variant = self.session.get(ContentVariant, job.variant_id)
        account = self.session.get(PlatformAccount, job.account_id)
        if variant is None or account is None:
            return self.jobs.transition(
                job, "FAILED", error="variant or account missing during reconciliation"
            )

        attempt = _latest_submitted_attempt(self.session, job.id)
        remote_id = job.external_post_id or (attempt and attempt.receipt.get("remote_id"))
        if not remote_id:
            return self.jobs.transition(
                job,
                "NEEDS_MANUAL_ACTION",
                error="no durable remote id to reconcile against",
            )

        result: SubmitResult = adapter.query(
            JobContext(job=job, variant=variant, account=account), remote_id=remote_id
        )
        if result.outcome == "published":
            self.posts.upsert(
                workspace_id=job.workspace_id,
                account_id=job.account_id,
                platform=account.platform,
                external_post_id=result.external_post_id or remote_id,
                source="server",
                job_id=job.id,
                variant_id=job.variant_id,
                external_url=result.external_url,
            )
            return self.jobs.transition(
                job,
                "PUBLISHED",
                external_post_id=result.external_post_id or remote_id,
            )
        if result.outcome == "accepted":
            return self.jobs.transition(job, "PROCESSING")
        if result.outcome == "auth_required":
            return self.jobs.transition(job, "AUTH_REQUIRED", error=result.error)
        if result.retryable:
            return self.jobs.transition(job, "RETRY_WAIT", error=result.error)
        return self.jobs.transition(
            job, "NEEDS_MANUAL_ACTION", error=result.error or "reconciliation inconclusive"
        )


def _adapter_for(mode: str) -> PublishAdapter | None:
    from app.services.publishing.adapters import AssistedAdapter

    if mode == "assisted":
        return AssistedAdapter()
    if mode == "server":
        return UnactivatedServerAdapter()
    return None


def _has_query(adapter: PublishAdapter) -> bool:
    query = getattr(adapter, "query", None)
    return callable(query) and getattr(adapter, "query_supported", False)
