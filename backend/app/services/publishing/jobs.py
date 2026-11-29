"""Publish job state machine, dispatcher, lease recovery and outbox.

Deterministic rules:
- Adapters never set job state; this module owns transitions.
- Transitions are guarded by the job's current status (conditional UPDATE).
- A lease (lease_owner + lease_token + lease_expires_at) protects in-flight
  jobs; workers claim atomically, renew with the token and are refused on
  write-back once the lease expired or was stolen. A scanner recovers
  expired leases.
- Submit timeout => RECONCILING; without a reliable remote id we never
  silently re-SUBMIT — the job goes to NEEDS_MANUAL_ACTION.
- Retries only for retryable errors with exponential backoff; AUTH_REQUIRED
  and REJECTED are terminal for automation.
- Every state-changing dispatch writes an outbox event in the same
  transaction so a crashed dispatcher can be replayed.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.models.local_publish import LocalPublishRunner
from app.models.publish_hub import (
    JOB_STATUSES,
    OutboxEvent,
    PublishAttempt,
    PublishJob,
)
from app.models.publishing import ContentVariant, PlatformAccount, PublishApproval
from app.services.publishing.adapters import (
    AssistedAdapter,
    JobContext,
    PublishAdapter,
    UnactivatedServerAdapter,
)
from app.services.publishing.preflight import preflight_target
from app.services.publishing.routing import (
    LOCAL_BROWSER_MODE,
    ONLINE_WINDOW_SECONDS,
)

LEASE_SECONDS = 120
RENEW_EVERY_SECONDS = 30
MAX_ATTEMPTS = 5

# Allowed automatic transitions. One table serves the API, workers, webhooks
# and manual actions.
TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"APPROVED", "SCHEDULED", "QUEUED", "CANCELLED", "BLOCKED"},
    "APPROVED": {"QUEUED", "CANCELLED", "SCHEDULED"},
    "SCHEDULED": {"QUEUED", "CANCELLED", "BLOCKED"},
    "QUEUED": {"VALIDATING", "CANCELLED", "BLOCKED"},
    "VALIDATING": {
        "UPLOADING", "SUBMITTING", "QUEUED", "FAILED",
        "AUTH_REQUIRED", "CANCELLED", "BLOCKED",
    },
    "UPLOADING": {"SUBMITTING", "QUEUED", "FAILED", "RETRY_WAIT", "CANCELLED"},
    "SUBMITTING": {
        "SUBMITTED", "PUBLISHED", "RETRY_WAIT", "RECONCILING",
        "AUTH_REQUIRED", "REJECTED", "NEEDS_MANUAL_ACTION", "FAILED",
    },
    "SUBMITTED": {"PROCESSING", "PUBLISHED", "REJECTED", "RECONCILING"},
    "PROCESSING": {"PUBLISHED", "REJECTED", "RECONCILING"},
    "RETRY_WAIT": {"QUEUED", "FAILED", "CANCELLED", "BLOCKED"},
    "RECONCILING": {
        "PUBLISHED", "PROCESSING", "NEEDS_MANUAL_ACTION", "MANUAL_REPORTED",
        "FAILED", "RETRY_WAIT", "AUTH_REQUIRED", "CANCELLED",
    },
    "NEEDS_MANUAL_ACTION": {"MANUAL_REPORTED", "QUEUED", "CANCELLED"},
    # Verified platform evidence may upgrade a manual report later.
    "MANUAL_REPORTED": {"PUBLISHED", "CANCELLED"},
    "AUTH_REQUIRED": {"QUEUED", "CANCELLED", "BLOCKED"},
    "BLOCKED": {"APPROVED", "CANCELLED", "QUEUED"},
    "FAILED": {"QUEUED", "CANCELLED"},
    # SIMULATED is a historical terminal status only; nothing transitions to it.
}

TERMINAL_STATUSES = {
    "PUBLISHED", "SIMULATED", "MANUAL_REPORTED", "FAILED", "REJECTED", "CANCELLED"
}

ADAPTERS: dict[str, PublishAdapter] = {
    "assisted": AssistedAdapter(),
    "server": UnactivatedServerAdapter(),
}


class JobError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def request_digest(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()


class JobService:
    def __init__(self, session: Session, owner: str = "dispatcher") -> None:
        self.session = session
        self.owner = owner

    # --- outbox ------------------------------------------------------------

    def emit(self, job: PublishJob, event_type: str, payload: dict) -> OutboxEvent:
        event = OutboxEvent(
            id=str(uuid4()),
            event_id=f"{job.id}:{event_type}:{job.attempt_count}:{uuid4().hex[:8]}",
            workspace_id=job.workspace_id,
            event_type=event_type,
            aggregate_id=job.id,
            payload=payload,
            status="pending",
            attempts=0,
        )
        self.session.add(event)
        self.session.flush()
        return event

    # --- guarded transitions ------------------------------------------------

    def transition(
        self,
        job: PublishJob,
        to_status: str,
        *,
        error: str | None = None,
        next_attempt_at: datetime | None = None,
        external_post_id: str | None = None,
        scheduled_at: datetime | None = None,
        clear_lease: bool = False,
    ) -> PublishJob:
        if to_status not in JOB_STATUSES:
            raise JobError("bad_status", f"Unknown status {to_status}")
        allowed = TRANSITIONS.get(job.status, set())
        if to_status not in allowed:
            raise JobError(
                "illegal_transition", f"{job.status} -> {to_status} is not allowed"
            )
        values: dict = {
            "status": to_status,
            "last_error": error if error is not None else job.last_error,
            "next_attempt_at": next_attempt_at,
            "external_post_id": external_post_id or job.external_post_id,
            "scheduled_at": scheduled_at if scheduled_at is not None else job.scheduled_at,
            "updated_at": utc_now(),
        }
        if clear_lease:
            values.update(lease_owner=None, lease_token=None, lease_expires_at=None)
        rows = self.session.execute(
            update(PublishJob)
            .where(PublishJob.id == job.id, PublishJob.status == job.status)
            .values(**values)
            .execution_options(synchronize_session=False)
        ).rowcount
        if rows != 1:
            self.session.rollback()
            raise JobError("lost_race", "Job changed concurrently; abort transition")
        self.session.refresh(job)
        return job

    # --- leasing ------------------------------------------------------------

    def claim(self, job_id: str, *, worker_id: str) -> PublishJob | None:
        """Atomically claim a QUEUED job: QUEUED -> VALIDATING with a lease token.

        A second claimer loses the conditional UPDATE (either the status no
        longer matches or the lease is still valid), so two workers can never
        both execute the same job.
        """
        now = utc_now()
        token = uuid4().hex
        rows = self.session.execute(
            update(PublishJob)
            .where(
                PublishJob.id == job_id,
                PublishJob.status == "QUEUED",
                PublishJob.mode != "mock",
                or_(
                    PublishJob.lease_expires_at.is_(None),
                    PublishJob.lease_expires_at < now,
                ),
            )
            .values(
                status="VALIDATING",
                lease_owner=worker_id,
                lease_token=token,
                lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        if rows != 1:
            return None
        self.session.commit()
        # synchronize_session=False skips in-memory attribute sync; reload so
        # the returned job carries the claimed status and lease token.
        self.session.expire_all()
        return self.session.get(PublishJob, job_id)

    def renew(self, job: PublishJob, *, worker_id: str, token: str) -> bool:
        now = utc_now()
        rows = self.session.execute(
            update(PublishJob)
            .where(
                PublishJob.id == job.id,
                PublishJob.lease_owner == worker_id,
                PublishJob.lease_token == token,
            )
            .values(lease_expires_at=now + timedelta(seconds=LEASE_SECONDS))
            .execution_options(synchronize_session=False)
        ).rowcount
        if rows != 1:
            self.session.rollback()
            return False
        self.session.commit()
        return True

    def release(self, job: PublishJob) -> None:
        self.session.execute(
            update(PublishJob)
            .where(PublishJob.id == job.id, PublishJob.lease_owner == self.owner)
            .values(lease_owner=None, lease_token=None, lease_expires_at=None)
            .execution_options(synchronize_session=False)
        )
        self.session.refresh(job)

    # --- scheduling ---------------------------------------------------------

    def queue_due_jobs(self, workspace_id: str, *, limit: int = 100) -> int:
        """SCHEDULED -> QUEUED (due + approval still active) and RETRY_WAIT -> QUEUED.

        The scheduler calls this every tick, so future scheduled publishes and
        backoff retries execute even when no page request arrives.
        """
        now = utc_now()
        due = list(
            self.session.execute(
                select(PublishJob)
                .where(
                    PublishJob.workspace_id == workspace_id,
                    PublishJob.mode != "mock",
                    PublishJob.status.in_(["SCHEDULED", "RETRY_WAIT"]),
                    or_(
                        and_(
                            PublishJob.status == "SCHEDULED",
                            PublishJob.scheduled_at.is_not(None),
                            PublishJob.scheduled_at <= now,
                        ),
                        and_(
                            PublishJob.status == "RETRY_WAIT",
                            PublishJob.next_attempt_at.is_not(None),
                            PublishJob.next_attempt_at <= now,
                        ),
                    ),
                )
                .order_by(PublishJob.created_at)
                .limit(limit)
            ).scalars()
        )
        queued = 0
        for job in due:
            if job.status == "SCHEDULED":
                approval = self.session.get(PublishApproval, job.approval_id)
                if approval is None or approval.status != "active":
                    self.transition(
                        job, "BLOCKED", error="approval no longer active at scheduled time"
                    )
                    continue
            self.transition(job, "QUEUED", clear_lease=True)
            queued += 1
        return queued

    def due_jobs(self, workspace_id: str, *, limit: int = 20) -> list[PublishJob]:
        now = utc_now()
        return list(
            self.session.execute(
                select(PublishJob)
                .where(
                    PublishJob.workspace_id == workspace_id,
                    PublishJob.mode.in_(("assisted", "server")),
                    PublishJob.status == "QUEUED",
                    or_(
                        PublishJob.next_attempt_at.is_(None),
                        PublishJob.next_attempt_at <= now,
                    ),
                )
                .order_by(PublishJob.created_at)
                .limit(limit)
            ).scalars()
        )

    def reconcilable_jobs(self, workspace_id: str, *, limit: int = 20) -> list[PublishJob]:
        return list(
            self.session.execute(
                select(PublishJob)
                .where(
                    PublishJob.workspace_id == workspace_id,
                    PublishJob.status == "RECONCILING",
                )
                .order_by(PublishJob.updated_at)
                .limit(limit)
            ).scalars()
        )

    def _local_lease_owner_offline(self, job: PublishJob, now: datetime) -> bool:
        if job.mode != LOCAL_BROWSER_MODE or not job.lease_owner:
            return False
        runner = self.session.get(LocalPublishRunner, job.lease_owner)
        if runner is None or runner.status != "active":
            return True
        heartbeat = _as_utc(runner.last_heartbeat_at)
        if heartbeat is None:
            return True
        return heartbeat < now - timedelta(seconds=ONLINE_WINDOW_SECONDS)

    def recover_expired_leases(self, workspace_id: str) -> int:
        """Recover jobs whose worker died with the lease held.

        VALIDATING/UPLOADING/RETRY_WAIT go back to QUEUED; SUBMITTING is
        ambiguous (the platform may have accepted it) and goes to RECONCILING —
        never blindly re-submitted.

        Local jobs also recover when the lease owner's heartbeat has been
        stale for ``ONLINE_WINDOW_SECONDS``. The local lease is deliberately
        long (30 min) because a desktop upload can be slow, but a dead runner
        must not leave the UI saying "SUBMITTING" for half an hour. The job
        still goes to RECONCILING, so no automatic re-submit can happen.
        """
        now = utc_now()
        jobs = list(
            self.session.execute(
                select(PublishJob).where(
                    PublishJob.workspace_id == workspace_id,
                    PublishJob.lease_expires_at.is_not(None),
                    PublishJob.status.in_(
                        {
                            "SUBMITTING",
                            "SUBMITTED",
                            "PROCESSING",
                            "VALIDATING",
                            "UPLOADING",
                            "RETRY_WAIT",
                        }
                    ),
                )
            ).scalars()
        )
        recovered = 0
        for job in jobs:
            expires_at = _as_utc(job.lease_expires_at)
            expired = expires_at is not None and expires_at < now
            offline = self._local_lease_owner_offline(job, now)
            if not expired and not offline:
                continue
            if job.status == "SUBMITTING":
                target = "RECONCILING"
            elif job.mode == LOCAL_BROWSER_MODE and job.status in {"SUBMITTED", "PROCESSING"}:
                # The local runner stopped renewing after submitting; the
                # result is unknown, so reconcile instead of re-submitting.
                target = "RECONCILING"
            elif job.status in {"VALIDATING", "UPLOADING", "RETRY_WAIT"}:
                target = "QUEUED"
            else:
                continue
            self.transition(
                job,
                target,
                error="lease expired; recovered" if expired else "local runner offline; recovered",
                clear_lease=True,
            )
            self.emit(
                job,
                "job.recovered",
                {
                    "from_lease": job.lease_owner,
                    "reason": "lease_expired" if expired else "runner_offline",
                },
            )
            recovered += 1
        return recovered

    # --- dispatch -----------------------------------------------------------

    def run_job(self, job: PublishJob) -> PublishJob:
        """Execute one claimed (VALIDATING) job.

        Preflight is re-run at execution time: the frozen variant, approval
        integrity, assets, account and schedule can all change between plan
        creation and dispatch, and documentation SUPPORTED never implies
        executable.
        """
        if job.mode == "mock":
            # Historical mock jobs are readable but must never execute, even
            # if a legacy record is still QUEUED/RETRY_WAIT.
            raise JobError("mock_forbidden", "Historical mock jobs cannot be executed")
        if job.status != "VALIDATING":
            raise JobError("not_runnable", f"Job is {job.status}, not VALIDATING")

        variant = self.session.get(ContentVariant, job.variant_id)
        if variant is None:
            raise JobError("variant_missing", "Variant disappeared before execution")
        target = {
            "variant_id": job.variant_id,
            "account_id": job.account_id,
            "approval_id": job.approval_id,
            "mode": job.mode,
            "scheduled_at": job.scheduled_at,
        }
        result = preflight_target(
            self.session,
            workspace_id=job.workspace_id,
            task_id=variant.task_id,
            target=target,
            job=job,
        )
        if not result.executable:
            self.transition(
                job, "BLOCKED", error=f"{result.reason_code}: {result.reason}", clear_lease=True
            )
            return job

        try:
            adapter = ADAPTERS.get(job.mode)
            if adapter is None:
                self.transition(
                    job, "FAILED", error=f"No adapter for mode {job.mode}", clear_lease=True
                )
                return job

            account = self.session.get(PlatformAccount, job.account_id)
            if account is None or account.status != "active":
                self.transition(
                    job, "AUTH_REQUIRED", error="Account inactive", clear_lease=True
                )
                return job

            attempt = PublishAttempt(
                id=str(uuid4()),
                job_id=job.id,
                attempt_no=job.attempt_count + 1,
                request_digest=request_digest(
                    {"variant_id": variant.id, "payload_hash": variant.payload_hash}
                ),
                receipt={},
            )
            self.session.add(attempt)
            self.session.execute(
                update(PublishJob)
                .where(PublishJob.id == job.id)
                .values(attempt_count=job.attempt_count + 1)
                .execution_options(synchronize_session=False)
            )
            self.session.flush()

            self.transition(job, "SUBMITTING")
            try:
                result = adapter.submit(
                    JobContext(job=job, variant=variant, account=account)
                )
            except Exception as exc:  # network/transport failure: reconcile
                self.transition(
                    job, "RECONCILING", error=f"submit raised: {exc.__class__.__name__}",
                    clear_lease=True,
                )
                attempt.error = str(exc)[:1000]
                attempt.finished_at = utc_now()
                self.session.flush()
                return job

            attempt.receipt = result.receipt
            attempt.finished_at = utc_now()
            self.session.flush()

            if result.outcome == "published":
                self.transition(
                    job, "PUBLISHED", external_post_id=result.external_post_id,
                    clear_lease=True,
                )
                if result.external_post_id:
                    from app.services.publishing.reconciliation import PublishedPostService

                    PublishedPostService(self.session).upsert(
                        workspace_id=job.workspace_id,
                        account_id=job.account_id,
                        platform=account.platform,
                        external_post_id=result.external_post_id,
                        source="server",
                        job_id=job.id,
                        variant_id=job.variant_id,
                        external_url=result.external_url,
                    )
            elif result.outcome == "accepted":
                self.transition(
                    job, "SUBMITTED", external_post_id=result.external_post_id,
                    clear_lease=True,
                )
            elif result.outcome == "handoff_ready":
                self.transition(job, "NEEDS_MANUAL_ACTION", clear_lease=True)
            elif result.outcome == "auth_required":
                self.transition(job, "AUTH_REQUIRED", error=result.error, clear_lease=True)
            elif result.retryable:
                if job.attempt_count >= MAX_ATTEMPTS:
                    self.transition(
                        job, "FAILED", error=result.error or "max attempts", clear_lease=True
                    )
                else:
                    backoff = (result.retry_after_seconds or 2) * (2 ** (job.attempt_count - 1))
                    self.transition(
                        job,
                        "RETRY_WAIT",
                        error=result.error,
                        next_attempt_at=utc_now() + timedelta(seconds=backoff),
                        clear_lease=True,
                    )
            else:
                self.transition(
                    job, "FAILED", error=result.error or "submit failed", clear_lease=True
                )

            self.emit(job, "job.updated", {"status": job.status})
            self.session.flush()
            return job
        finally:
            # Clear any lease still held (idempotent; transition already clears
            # on terminal moves but in-process errors must not leak a lease).
            if job.lease_owner == self.owner:
                self.release(job)

    # --- operator actions -----------------------------------------------------

    def cancel(self, job: PublishJob) -> PublishJob:
        if job.status in {"SUBMITTING", "SUBMITTED", "PROCESSING"}:
            raise JobError(
                "already_submitted",
                "Job already handed to the platform; it cannot be cancelled",
            )
        return self.transition(job, "CANCELLED", clear_lease=True)

    def reschedule(self, job: PublishJob, scheduled_at: datetime | None) -> PublishJob:
        if job.status in TERMINAL_STATUSES:
            raise JobError("terminal", "Cannot reschedule a terminal job")
        if job.status in {"SUBMITTING", "SUBMITTED", "PROCESSING"}:
            raise JobError("already_submitted", "Job already handed to the platform")
        job.scheduled_at = scheduled_at
        if job.status in {"APPROVED", "SCHEDULED", "DRAFT"}:
            self.transition(
                job,
                "SCHEDULED" if scheduled_at else "QUEUED",
                scheduled_at=scheduled_at,
            )
        # Changing the schedule changes the approved intent: execution-time
        # preflight requires re-approval when scheduled_at differs from the
        # approval hash.
        self.session.flush()
        return job

    def manual_report(
        self, job: PublishJob, external_post_id: str, external_url: str | None
    ) -> PublishJob:
        if job.status not in {"NEEDS_MANUAL_ACTION", "RECONCILING", "SUBMITTED", "PROCESSING"}:
            raise JobError(
                "illegal_transition",
                f"Manual report not allowed from {job.status}",
            )
        account = self.session.get(PlatformAccount, job.account_id)
        from app.services.publishing.reconciliation import PublishedPostService

        PublishedPostService(self.session).upsert(
            workspace_id=job.workspace_id,
            account_id=job.account_id,
            platform=account.platform if account else "",
            external_post_id=external_post_id,
            source="manual_report",
            job_id=job.id,
            variant_id=job.variant_id,
            external_url=external_url,
            published_at=utc_now(),
        )
        self.transition(
            job, "MANUAL_REPORTED", external_post_id=external_post_id, clear_lease=True
        )
        self.emit(
            job,
            "job.manual_report",
            {"external_post_id": external_post_id, "external_url": external_url},
        )
        self.session.flush()
        return job

    def mark_published_by_evidence(
        self,
        job: PublishJob,
        *,
        external_post_id: str,
        source: str,
        external_url: str | None = None,
    ) -> PublishJob:
        """Verified platform evidence upgrades MANUAL_REPORTED/RECONCILING -> PUBLISHED."""
        if job.status not in {"MANUAL_REPORTED", "RECONCILING", "SUBMITTED", "PROCESSING"}:
            raise JobError(
                "illegal_transition",
                f"Verified publication not allowed from {job.status}",
            )
        account = self.session.get(PlatformAccount, job.account_id)
        from app.services.publishing.reconciliation import PublishedPostService

        PublishedPostService(self.session).upsert(
            workspace_id=job.workspace_id,
            account_id=job.account_id,
            platform=account.platform if account else "",
            external_post_id=external_post_id,
            source=source,
            job_id=job.id,
            variant_id=job.variant_id,
            external_url=external_url,
        )
        return self.transition(
            job, "PUBLISHED", external_post_id=external_post_id, clear_lease=True
        )

    def retry(self, job: PublishJob) -> PublishJob:
        if job.status not in {
            "FAILED", "RETRY_WAIT", "NEEDS_MANUAL_ACTION", "AUTH_REQUIRED", "BLOCKED"
        }:
            raise JobError(
                "illegal_transition", f"Retry not allowed from {job.status}"
            )
        variant = self.session.get(ContentVariant, job.variant_id)
        if (
            job.mode == "local_browser"
            and job.scheduled_at is not None
            and variant is not None
            and variant.platform == "douyin"
        ):
            # Never turn a historical scheduled Douyin job into an immediate
            # repost silently. The operator must create a new, confirmed plan.
            raise JobError(
                "schedule_not_supported",
                "该抖音任务使用已停用的排期发布；请核对原作品后重新确认并创建立即发布的新计划",
            )
        job.last_error = None
        job.blocked_reason = None
        retried = self.transition(
            job, "QUEUED", error=None, next_attempt_at=None, clear_lease=True
        )
        retried.blocked_reason = None
        self.session.flush()
        return retried
