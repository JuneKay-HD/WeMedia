"""Single-active scheduler: relay outbox, expire stale leases, queue due runs.

Every tick is safe to run more than once: run/job claims are atomic conditional
updates and the outbox marks events ``leased`` before delivery. In production a
database leader-election lock keeps one active scheduler; the MVP single-process
mode simply runs this from a CLI or a periodic call.

The broker transport is a delivery detail. When no broker is configured the
relay executes the event handler directly in-process; when a broker is
configured it hands the event envelope to the routing function without ever
running the handler itself.
"""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.execution import WorkflowRun
from app.models.publish_hub import OutboxEvent
from app.models.workspace import Workspace
from app.services.publishing.dispatcher import Dispatcher
from app.services.workflow_execution import WorkflowExecutionService
from app.workers import outbox as outbox_helpers

logger = logging.getLogger(__name__)

HANDLER_BY_TYPE: dict[str, str] = {
    "workflow.run.requested": "run_workflow_event",
    "publish.job.due": "run_publish_event",
    "publish.job.reconcile_requested": "run_reconcile_event",
    "publish.job.updated": "noop_event",
    "task.status.changed": "noop_event",
    "job.updated": "noop_event",
    "job.manual_report": "noop_event",
    "job.recovered": "noop_event",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def _worker_id() -> str:
    return f"scheduler-{uuid4().hex[:8]}"


# --- in-process handlers (used only when no broker is configured) ------------


def _run_workflow_event(event: OutboxEvent) -> None:
    from app.services.task_runner import run_generation_task, run_media_task

    run_id = event.payload.get("run_id")
    stage = event.payload.get("stage", "content")
    task_id = event.aggregate_id
    if stage == "content":
        run_generation_task(task_id, run_id=run_id)
    else:
        run_media_task(task_id, run_id=run_id)


def _run_publish_event(event: OutboxEvent) -> None:
    with SessionLocal() as session:
        Dispatcher(session).run_due_jobs(event.workspace_id, limit=20)
        session.commit()


def _run_reconcile_event(event: OutboxEvent) -> None:
    with SessionLocal() as session:
        from app.services.publishing.reconciliation import ReconciliationService

        dispatcher = Dispatcher(session)
        for job in dispatcher.jobs.reconcilable_jobs(event.workspace_id, limit=20):
            try:
                ReconciliationService(session).reconcile_job(job)
            except Exception:  # pragma: no cover - platform transport failures
                logger.exception("Reconciliation of %s failed", job.id)
        session.commit()


def _noop_event(event: OutboxEvent) -> None:
    del event


def _default_handler(event_type: str):
    handler_name = HANDLER_BY_TYPE.get(event_type)
    if handler_name is None:
        return None
    return globals().get(f"_{handler_name}")


# --- broker delivery ----------------------------------------------------------


def _task_name_for(event_type: str) -> str:
    return {
        "workflow.run.requested": "content.execute_workflow",
        "publish.job.due": "publishing.execute_job",
        "publish.job.reconcile_requested": "publishing.reconcile_job",
        "analytics.sync.requested": "analytics.sync",
    }.get(event_type, "unknown.event")


def deliver(envelope_body: str) -> None:
    """Hand an event envelope to the broker. No-op without a broker URL.

    Unknown types are routed to the dead-letter queue. This runs in the relay
    process; workers receive the envelope and call the same application
    services the in-process handlers use.
    """
    from app.core.config import get_settings
    from app.schemas.events import EventEnvelope

    envelope = EventEnvelope.model_validate_json(envelope_body)
    settings = get_settings()
    if not settings.app_broker_url:
        logger.info("No broker configured; %s handled in-process", envelope.event_type)
        return
    from app.workers.celery_app import get_celery_app

    app = get_celery_app()
    if app is None:
        raise RuntimeError("Broker configured but Celery unavailable")
    route = envelope.queue_name() or "dead_letter"
    if (
        envelope.event_type == "workflow.run.requested"
        and envelope.payload.get("stage", "content") != "content"
    ):
        route = "media"
    app.send_task(
        "events.consume", args=[envelope.event_id], queue=route, task_id=envelope.event_id
    )


# --- relay --------------------------------------------------------------------


def relay_outbox(session: Session, *, limit: int = 100) -> int:
    """Claim pending events, deliver them outside the claim transaction,
    then acknowledge. Returns the number of events delivered.
    """
    from app.core.config import get_settings

    events = outbox_helpers.claim_batch(session, limit=limit)
    delivered = 0
    use_broker = bool(get_settings().app_broker_url)
    for event in events:
        try:
            if _default_handler(event.event_type) is None:
                outbox_helpers.mark_terminal_failed(session, event)
                continue
            if use_broker:
                deliver(outbox_helpers.event_body(event))
            else:
                handler = _default_handler(event.event_type)
                if handler is None:
                    logger.error("Unknown event type %s; parked as failed", event.event_type)
                    outbox_helpers.mark_terminal_failed(session, event)
                else:
                    handler(event)
            outbox_helpers.acknowledge(session, event)
            delivered += 1
        except Exception:  # pragma: no cover - broker/transport failures
            logger.exception("Delivery of %s failed", event.event_id)
            outbox_helpers.mark_failed(session, event)
    return delivered


# --- recovery -----------------------------------------------------------------


def expire_workflow_leases(session: Session) -> int:
    return WorkflowExecutionService(session).recover_expired_leases()


def expire_publish_leases(session: Session) -> int:
    workspaces = list(session.execute(select(Workspace.id)).scalars())
    dispatcher = Dispatcher(session)
    return sum(dispatcher.recover(workspace_id) for workspace_id in workspaces)


def run_due_workflow_runs(session: Session) -> int:
    """Queue outbox events for pending workflow runs with no live dispatch.

    This closes the gap between a crash after ``create_run`` but before the
    background task and a scheduler that never saw the task.
    """
    pending = list(
        session.execute(select(WorkflowRun).where(WorkflowRun.status == "pending")).scalars()
    )
    queued = 0
    for run in pending:
        from app.models.task import ContentTask

        task = session.get(ContentTask, run.task_id)
        workspace_id = task.workspace_id if task else None
        if workspace_id is None:
            continue
        outbox_helpers.emit(
            session,
            workspace_id=workspace_id,
            event_type="workflow.run.requested",
            aggregate_id=run.task_id,
            payload={"run_id": run.id, "stage": run.stage},
        )
        queued += 1
    if queued:
        session.commit()
    return queued


def scheduler_tick(session: Session, *, limit: int = 100) -> dict[str, int]:
    """One scheduler pass; safe to run repeatedly from a single active process."""
    outbox_helpers.requeue_leased(session)
    relayed = relay_outbox(session, limit=limit)
    workflow_leases = expire_workflow_leases(session)
    publish_leases = expire_publish_leases(session)
    scheduled_queued = queue_due_publish_jobs(session)
    workflow_runs = run_due_workflow_runs(session)
    publish_dispatches = queue_publish_dispatches(session)
    return {
        "relayed": relayed,
        "workflow_leases_recovered": workflow_leases,
        "publish_leases_recovered": publish_leases,
        "publish_jobs_queued": scheduled_queued,
        "workflow_runs_queued": workflow_runs,
        "publish_dispatches": publish_dispatches,
    }


def queue_due_publish_jobs(session: Session, *, limit: int = 100) -> int:
    """SCHEDULED/RETRY_WAIT -> QUEUED for every workspace; no page request needed."""
    workspaces = list(session.execute(select(Workspace.id)).scalars())
    dispatcher = Dispatcher(session)
    return sum(dispatcher.queue_due_jobs(workspace_id, limit=limit) for workspace_id in workspaces)


def queue_publish_dispatches(session):
    from app.models.publish_hub import PublishJob

    count = 0
    for job in session.scalars(
        select(PublishJob).where(
            PublishJob.mode != "mock", PublishJob.status.in_(["QUEUED", "RECONCILING"])
        )
    ):
        event_type = (
            "publish.job.due" if job.status == "QUEUED" else "publish.job.reconcile_requested"
        )
        pending = session.scalar(
            select(OutboxEvent.id)
            .where(
                OutboxEvent.aggregate_id == job.id,
                OutboxEvent.event_type == event_type,
                OutboxEvent.status.in_(["pending", "leased"]),
            )
            .limit(1)
        )
        if pending:
            continue
        outbox_helpers.emit(
            session,
            workspace_id=job.workspace_id,
            event_type=event_type,
            aggregate_id=job.id,
            payload={"job_id": job.id},
        )
        count += 1
    session.commit()
    return count
