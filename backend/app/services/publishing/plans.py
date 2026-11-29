"""Publish plan creation with HTTP-level idempotency.

Same ``(workspace_id, idempotency_key)`` returns the existing plan; the same
key with a different target spec fingerprint returns a 409 conflict.
Dry-run plans run all prechecks but create no dispatchable jobs and never
reach a platform.

The fingerprint covers task_id, dry_run, approval_id and normalized target
times so that a replayed intent with the same key and a changed approval,
task or schedule is a conflict, not a silent replay.
"""

import hashlib
import json
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.publish_hub import PublishJob, PublishPlan
from app.services.publishing.capabilities import SERVER_MODE
from app.services.publishing.preflight import PreflightResult, preflight_target
from app.services.publishing.variants import PublishingError


class PlanTarget(dict):
    """{variant_id, account_id, approval_id, mode, scheduled_at}"""


def tombstone_idempotency_key(plan: PublishPlan) -> str:
    """Free the original UI key when a plan is soft-deleted.

    The confirmation page derives its key deterministically from the task,
    content and targets. Re-confirming after deletion must create a new plan,
    not a permanent idempotency conflict, while the old audit row remains.
    """
    if plan.idempotency_key.startswith("deleted:"):
        return plan.idempotency_key
    return f"deleted:{plan.id}:{plan.idempotency_key[:120]}"


def _normalize_scheduled_at(value: object) -> str | None:
    if value is None:
        return None
    return str(value)


def spec_fingerprint(task_id: str, targets: list[dict], dry_run: bool) -> str:
    normalized = sorted(
        (
            json.dumps(
                {
                    "variant_id": t["variant_id"],
                    "account_id": t["account_id"],
                    "approval_id": t.get("approval_id"),
                    "mode": t.get("mode", SERVER_MODE),
                    "scheduled_at": _normalize_scheduled_at(t.get("scheduled_at")),
                },
                sort_keys=True,
            )
        )
        for t in targets
    )
    envelope = {"task_id": task_id, "dry_run": dry_run, "targets": normalized}
    return hashlib.sha256(json.dumps(envelope).encode()).hexdigest()


class PlanService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_plan(
        self,
        workspace_id: str,
        task_id: str,
        *,
        idempotency_key: str,
        targets: list[dict],
        dry_run: bool = False,
    ) -> tuple[PublishPlan, list[PublishJob], bool]:
        """Returns (plan, jobs, created). ``created=False`` on replay."""
        if not targets:
            raise PublishingError("empty_plan", "Publish plan needs at least one target")

        fingerprint = spec_fingerprint(task_id, targets, dry_run)
        existing = self.session.execute(
            select(PublishPlan).where(
                PublishPlan.workspace_id == workspace_id,
                PublishPlan.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.deleted_at is not None:
                # Legacy deleted plans still own the key. Release it and
                # continue creating a fresh intent for this confirmation.
                existing.idempotency_key = tombstone_idempotency_key(existing)
                self.session.flush()
            else:
                if existing.spec_fingerprint != fingerprint:
                    raise PublishingError(
                        "idempotency_conflict",
                        "Idempotency key already used with a different target spec",
                    )
                jobs = list(
                    self.session.execute(
                        select(PublishJob).where(PublishJob.plan_id == existing.id)
                    ).scalars()
                )
                return existing, jobs, False

        # Run the full preflight before creating anything so an invalid target
        # (including a historical mock mode) is rejected up front.
        preflight_results: list[PreflightResult] = []
        for target in targets:
            result = preflight_target(
                self.session,
                workspace_id=workspace_id,
                task_id=task_id,
                target=target,
            )
            preflight_results.append(result)
            if not result.executable and result.reason_code == "mock_forbidden":
                raise PublishingError("mock_forbidden", result.reason)
            if not result.executable and result.reason_code in {
                "bad_mode",
                "approval_required",
            }:
                raise PublishingError(result.reason_code, result.reason)

        plan = PublishPlan(
            id=str(uuid4()),
            workspace_id=workspace_id,
            task_id=task_id,
            idempotency_key=idempotency_key,
            spec_fingerprint=fingerprint,
            status="ready" if not dry_run else "dry_run",
            dry_run=dry_run,
            summary={"target_count": len(targets)},
        )
        jobs: list[PublishJob] = []
        for target, result in zip(targets, preflight_results, strict=True):
            job = self._preflight_job(
                workspace_id, plan, target, dry_run=dry_run, result=result
            )
            if not dry_run and job.status == "APPROVED":
                # Future schedules wait in SCHEDULED and the scheduler moves
                # them to QUEUED once due; immediate publishes dispatch now.
                job.status = "SCHEDULED" if job.scheduled_at else "QUEUED"
            jobs.append(job)
        plan.summary = self._summarize(jobs)

        self.session.add(plan)
        self.session.add_all(jobs)
        try:
            self.session.flush()
        except IntegrityError as exc:
            self.session.rollback()
            # Distinguish: same idempotency key (concurrent replay) vs. a
            # target uniqueness conflict (account+variant+publish_action).
            winner = self.session.execute(
                select(PublishPlan).where(
                    PublishPlan.workspace_id == workspace_id,
                    PublishPlan.idempotency_key == idempotency_key,
                )
            ).scalar_one_or_none()
            if winner is not None:
                if winner.deleted_at is not None:
                    raise PublishingError(
                        "idempotency_conflict",
                        "该发布意图对应的计划已删除；请重新确认后创建新的发布意图",
                    ) from None
                if winner.spec_fingerprint != fingerprint:
                    raise PublishingError(
                        "idempotency_conflict",
                        "Idempotency key already used with a different target spec",
                    ) from None
                jobs = list(
                    self.session.execute(
                        select(PublishJob).where(PublishJob.plan_id == winner.id)
                    ).scalars()
                )
                return winner, jobs, False
            raise PublishingError(
                "target_conflict",
                "A publish job for this account/variant/action already exists",
            ) from exc
        return plan, jobs, True

    def _preflight_job(
        self,
        workspace_id: str,
        plan: PublishPlan,
        target: dict,
        *,
        dry_run: bool,
        result: PreflightResult,
    ) -> PublishJob:
        mode = target.get("mode", SERVER_MODE)

        status = "APPROVED"
        blocked_reason = None
        if not result.executable:
            status, blocked_reason = "BLOCKED", f"{result.reason_code}: {result.reason}"

        if dry_run and status == "APPROVED":
            status = "DRAFT"

        return PublishJob(
            id=str(uuid4()),
            workspace_id=workspace_id,
            plan_id=plan.id,
            variant_id=target["variant_id"],
            account_id=target["account_id"],
            approval_id=target.get("approval_id"),
            publish_action="publish",
            mode=mode,
            status=status,
            scheduled_at=target.get("scheduled_at"),
            blocked_reason=blocked_reason,
            attempt_count=0,
        )

    @staticmethod
    def _summarize(jobs: list[PublishJob]) -> dict:
        counts: dict[str, int] = {}
        for job in jobs:
            counts[job.status] = counts.get(job.status, 0) + 1
        return {"target_count": len(jobs), "by_status": counts}

    def refresh_plan_summary(self, plan: PublishPlan) -> None:
        jobs = list(
            self.session.execute(
                select(PublishJob).where(PublishJob.plan_id == plan.id)
            ).scalars()
        )
        plan.summary = {**(plan.summary or {}), **self._summarize(jobs)}
        terminal = {
            "PUBLISHED", "SIMULATED", "MANUAL_REPORTED", "FAILED",
            "CANCELLED", "REJECTED", "BLOCKED", "NEEDS_MANUAL_ACTION",
        }
        if all(j.status in terminal for j in jobs):
            plan.status = "finished"
        elif plan.status == "finished":
            # A retried/requeued job must not leave the raw plan status stuck
            # at finished; the UI derives the display label from job states.
            plan.status = "ready"
        self.session.flush()

    def get_plan(self, workspace_id: str, plan_id: str) -> PublishPlan | None:
        plan = self.session.get(PublishPlan, plan_id)
        if plan is None or plan.workspace_id != workspace_id or plan.deleted_at is not None:
            return None
        return plan

    def get_job(self, workspace_id: str, job_id: str) -> PublishJob | None:
        job = self.session.get(PublishJob, job_id)
        if job is None or job.workspace_id != workspace_id:
            return None
        return job
