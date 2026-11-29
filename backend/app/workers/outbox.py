"""Transactional outbox helpers shared by publishing and workflow dispatch.

The outbox row is written in the same transaction as the business change it
describes. A relay then claims pending rows in a short transaction, delivers
them outside the transaction, and acknowledges in another short transaction.
Losing the acknowledgement only duplicates a message — consumers must be
idempotent, which the run/job lease and status guards already provide.
"""

import logging
import random
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.models.publish_hub import OutboxEvent

logger = logging.getLogger(__name__)

EVENT_ID_PREFIX = "evt"


def utc_now() -> datetime:
    return datetime.now(UTC)


def emit(
    session: Session,
    *,
    workspace_id: str,
    event_type: str,
    aggregate_id: str,
    payload: dict,
    event_id: str | None = None,
) -> OutboxEvent:
    """Append a pending outbox event in the caller's (uncommitted) transaction."""
    event = OutboxEvent(
        id=str(uuid4()),
        event_id=event_id or f"{EVENT_ID_PREFIX}-{uuid4().hex}",
        workspace_id=workspace_id,
        event_type=event_type,
        aggregate_id=aggregate_id,
        payload=payload,
        status="pending",
        attempts=0,
    )
    session.add(event)
    session.flush()
    return event


def event_body(event: OutboxEvent) -> str:
    from app.schemas.events import EventEnvelope

    envelope = EventEnvelope(
        event_id=event.event_id,
        event_type=event.event_type,
        workspace_id=event.workspace_id,
        aggregate_id=event.aggregate_id,
        occurred_at=event.created_at,
        payload=event.payload,
    )
    return envelope.model_dump_json()


def claim_batch(session: Session, *, limit: int = 100) -> list[OutboxEvent]:
    now, owner = utc_now(), uuid4().hex
    ids = list(
        session.scalars(
            select(OutboxEvent.id)
            .where(
                OutboxEvent.status == "pending",
                or_(OutboxEvent.next_attempt_at.is_(None), OutboxEvent.next_attempt_at <= now),
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .limit(limit)
        )
    )
    if not ids:
        return []
    session.execute(
        update(OutboxEvent)
        .where(OutboxEvent.id.in_(ids), OutboxEvent.status == "pending")
        .values(
            status="leased",
            attempts=OutboxEvent.attempts + 1,
            dispatched_at=now,
            lease_owner=owner,
            lease_expires_at=now + timedelta(seconds=120),
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.expire_all()
    return list(
        session.scalars(
            select(OutboxEvent).where(
                OutboxEvent.lease_owner == owner, OutboxEvent.status == "leased"
            )
        )
    )


def acknowledge(session: Session, event: OutboxEvent) -> None:
    session.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event.id,
            OutboxEvent.status == "leased",
            OutboxEvent.lease_owner == event.lease_owner,
        )
        .values(
            status="dispatched", dispatched_at=utc_now(), lease_owner=None, lease_expires_at=None
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()


def mark_failed(session: Session, event: OutboxEvent) -> None:
    """A delivery that failed cleanly goes back to pending for a later retry."""
    session.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event.id,
            OutboxEvent.status == "leased",
            OutboxEvent.lease_owner == event.lease_owner,
        )
        .values(
            status="pending",
            dispatched_at=None,
            lease_owner=None,
            lease_expires_at=None,
            next_attempt_at=utc_now()
            + timedelta(seconds=random.uniform(0, min(300, 2**event.attempts))),
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.expire(event)


def mark_terminal_failed(session: Session, event: OutboxEvent) -> None:
    """A message that can never succeed (e.g. unknown type) is parked failed."""
    session.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event.id,
            OutboxEvent.status == "leased",
            OutboxEvent.lease_owner == event.lease_owner,
        )
        .values(status="failed", dispatched_at=None, lease_owner=None, lease_expires_at=None)
        .execution_options(synchronize_session=False)
    )
    session.commit()


def requeue_leased(session: Session) -> int:
    rows = session.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.status == "leased",
            or_(OutboxEvent.lease_expires_at.is_(None), OutboxEvent.lease_expires_at <= utc_now()),
        )
        .values(status="pending", dispatched_at=None, lease_owner=None, lease_expires_at=None)
        .execution_options(synchronize_session=False)
    ).rowcount
    session.commit()
    session.expire_all()
    return rows


def load_event(session: Session, event_id: str) -> OutboxEvent | None:
    return session.scalar(select(OutboxEvent).where(OutboxEvent.event_id == event_id))


def claim_one(session: Session, event_id: str) -> OutboxEvent | None:
    event = load_event(session, event_id)
    if event is None:
        return None
    owner = uuid4().hex
    now = utc_now()
    rows = session.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event.id,
            OutboxEvent.status == "pending",
            or_(OutboxEvent.next_attempt_at.is_(None), OutboxEvent.next_attempt_at <= now),
        )
        .values(
            status="leased",
            lease_owner=owner,
            lease_expires_at=now + timedelta(seconds=120),
            attempts=OutboxEvent.attempts + 1,
            dispatched_at=now,
        )
        .execution_options(synchronize_session=False)
    ).rowcount
    session.commit()
    session.expire_all()
    return load_event(session, event_id) if rows == 1 else None
