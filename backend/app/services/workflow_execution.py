"""Workflow execution ledger service.

Lease semantics: a worker atomically claims a run with a conditional UPDATE
carrying its worker id and a fresh token; renewal and write-back must present
the current token, so a stale worker whose lease was stolen cannot write.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.execution import NodeExecution, WorkflowRun

LEASE_SECONDS = 120
RENEW_EVERY_SECONDS = 30


def utc_now() -> datetime:
    return datetime.now(UTC)


class ExecutionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def content_hash(content: dict | None) -> str:
    serialized = json.dumps(content or {}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class WorkflowExecutionService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_run(
        self, *, task_id: str, stage: str, input_hash: str, generation: int | None = None
    ) -> WorkflowRun:
        if generation is None:
            latest = self.session.scalar(
                select(func.max(WorkflowRun.generation)).where(
                    WorkflowRun.task_id == task_id,
                    WorkflowRun.stage == stage,
                )
            )
            generation = (latest or 0) + 1
        run = WorkflowRun(
            id=str(uuid4()),
            task_id=task_id,
            stage=stage,
            generation=generation,
            input_hash=input_hash,
            status="pending",
            attempt_count=0,
            cancel_requested=False,
            state_version=0,
        )
        self.session.add(run)
        self.session.flush()
        return run

    def get_run(self, run_id: str) -> WorkflowRun | None:
        return self.session.get(WorkflowRun, run_id)

    def latest_pending_run(self, task_id: str, stage: str) -> WorkflowRun | None:
        """Newest not-yet-claimed run for a stage; callers then claim it atomically."""
        return self.session.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.task_id == task_id,
                WorkflowRun.stage == stage,
                WorkflowRun.status == "pending",
            )
            .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
        )

    def claim(self, run_id: str, *, worker_id: str) -> WorkflowRun | None:
        """Atomically claim a pending run; returns the run with a fresh token."""
        now = utc_now()
        token = uuid4().hex
        rows = self.session.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id == run_id,
                WorkflowRun.status == "pending",
                WorkflowRun.cancel_requested.is_(False),
            )
            .values(
                status="running",
                lease_owner=worker_id,
                lease_token=token,
                lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                attempt_count=WorkflowRun.attempt_count + 1,
                started_at=now,
                state_version=WorkflowRun.state_version + 1,
            )
        ).rowcount
        if rows != 1:
            self.session.rollback()
            return None
        self.session.commit()
        run = self.session.get(WorkflowRun, run_id)
        return run

    def renew(self, run_id: str, *, worker_id: str, token: str) -> bool:
        now = utc_now()
        rows = self.session.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id == run_id,
                WorkflowRun.lease_owner == worker_id,
                WorkflowRun.lease_token == token,
                WorkflowRun.status == "running",
            )
            .values(lease_expires_at=now + timedelta(seconds=LEASE_SECONDS))
        ).rowcount
        if rows != 1:
            self.session.rollback()
            return False
        self.session.commit()
        return True

    def check_cancelled(self, run_id: str) -> bool:
        run = self.session.get(WorkflowRun, run_id)
        if run is None:
            return False
        # The lease-renewal loop writes from a different session; refresh so a
        # cancellation set elsewhere is visible at this node boundary.
        self.session.refresh(run)
        return run.cancel_requested

    def record_node(
        self,
        run_id: str,
        *,
        node: str,
        input_hash: str,
        provider: str | None = None,
        model: str | None = None,
        parameters: dict | None = None,
        remote_task_id: str | None = None,
        request_digest: str | None = None,
    ) -> NodeExecution:
        previous = self.session.scalar(
            select(NodeExecution.attempt_no)
            .where(NodeExecution.run_id == run_id, NodeExecution.node == node)
            .order_by(NodeExecution.attempt_no.desc())
        )
        attempt_no = (previous or 0) + 1
        execution = NodeExecution(
            id=str(uuid4()),
            run_id=run_id,
            node=node,
            attempt_no=attempt_no,
            input_hash=input_hash,
            provider=provider,
            model=model,
            parameters=parameters or {},
            remote_task_id=remote_task_id,
            request_digest=request_digest,
        )
        self.session.add(execution)
        self.session.flush()
        return execution

    def finish_node(
        self,
        execution: NodeExecution,
        *,
        result_ref: str | None = None,
        error: str | None = None,
        error_category: str | None = None,
        remote_task_id: str | None = None,
    ) -> None:
        if remote_task_id:
            execution.remote_task_id = remote_task_id
        execution.result_ref = result_ref
        execution.error = error
        execution.error_category = error_category
        execution.finished_at = utc_now()
        self.session.flush()

    def finish_run(
        self,
        run: WorkflowRun,
        *,
        status: str,
        error: str | None = None,
        token: str | None = None,
        worker_id: str | None = None,
    ) -> bool:
        """Write back the final run state; an expired/foreign lease is refused."""
        conditions = [WorkflowRun.id == run.id]
        if token and worker_id:
            conditions += [
                WorkflowRun.lease_owner == worker_id,
                WorkflowRun.lease_token == token,
            ]
        rows = self.session.execute(
            update(WorkflowRun)
            .where(*conditions)
            .values(
                status=status,
                last_error=error,
                lease_owner=None,
                lease_token=None,
                lease_expires_at=None,
                finished_at=utc_now(),
                state_version=WorkflowRun.state_version + 1,
            )
        ).rowcount
        if rows != 1:
            self.session.rollback()
            return False
        self.session.commit()
        return True

    def request_cancel(self, run_id: str) -> bool:
        run = self.session.get(WorkflowRun, run_id)
        if run is None or run.status not in {"pending", "running"}:
            return False
        run.cancel_requested = True
        run.state_version += 1
        self.session.commit()
        return True

    def recover_expired_leases(self) -> int:
        """Return expired in-flight runs to pending so the scheduler re-claims."""
        now = utc_now()
        expired = list(
            self.session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.status == "running",
                    WorkflowRun.lease_expires_at < now,
                )
            ).scalars()
        )
        recovered = 0
        for run in expired:
            run.status = "pending"
            run.lease_owner = None
            run.lease_token = None
            run.lease_expires_at = None
            run.state_version += 1
            recovered += 1
        if recovered:
            self.session.commit()
        return recovered
