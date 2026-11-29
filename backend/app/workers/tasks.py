"""Stable worker entry points.

These are called by Celery tasks and the in-process fallback alike. They take
database ids only — never execution contexts — and load authoritative state
from the database themselves.
"""

from app.services.task_runner import run_generation_task, run_media_task


def generate_content(task_id: str, run_id: str | None = None) -> None:
    """Run one content-stage workflow run."""
    run_generation_task(task_id, run_id=run_id)


def generate_media(task_id: str, run_id: str | None = None) -> None:
    """Run one media-stage workflow run."""
    run_media_task(task_id, run_id=run_id)


def execute_workflow(run_id: str) -> None:
    """Broker entrypoint: the payload carries the run id; the task id is
    resolved from the run row."""
    from app.core.database import SessionLocal
    from app.models.execution import WorkflowRun

    with SessionLocal() as session:
        run = session.get(WorkflowRun, run_id)
        if run is None:
            return
        task_id, stage = run.task_id, run.stage
    if stage == "content":
        run_generation_task(task_id, run_id=run_id)
    else:
        run_media_task(task_id, run_id=run_id)


def consume_event(event_id: str) -> None:
    """Load only authoritative outbox data; acceptance is not completion."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.core.database import SessionLocal
    from app.models.publish_hub import InboxReceipt
    from app.workers.outbox import load_event
    from app.workers.scheduler import _default_handler

    with SessionLocal() as session:
        event = load_event(session, event_id)
        if event is None:
            raise ValueError("Unknown event id")
        receipt = session.scalar(
            select(InboxReceipt).where(
                InboxReceipt.consumer == "events-v1", InboxReceipt.event_id == event_id
            )
        )
        if receipt and receipt.completed_at:
            return
        if receipt is None:
            receipt = InboxReceipt(id=str(uuid4()), consumer="events-v1", event_id=event_id)
            session.add(receipt)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                receipt = session.scalar(
                    select(InboxReceipt).where(
                        InboxReceipt.consumer == "events-v1", InboxReceipt.event_id == event_id
                    )
                )
                if receipt.completed_at:
                    return
        handler = _default_handler(event.event_type)
        if handler is None:
            raise ValueError("Unsupported event type")
        from app.core.logging import log_context

        with log_context(
            workspace_id=event.workspace_id,
            task_id=event.aggregate_id if event.event_type.startswith("workflow.") else None,
            run_id=event.payload.get("run_id"),
            job_id=event.payload.get("job_id"),
            trace_id=event.event_id,
        ):
            handler(event)
        receipt.completed_at = datetime.now(UTC)
        session.commit()
