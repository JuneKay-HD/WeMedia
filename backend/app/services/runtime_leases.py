"""Database conditional leases; no process-local leadership assumptions."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError

from app.models.runtime import RuntimeLease


def acquire(session, name, owner, *, seconds=120):
    now = datetime.now(UTC)
    expiry = now + timedelta(seconds=seconds)
    changed = session.execute(
        update(RuntimeLease)
        .where(
            RuntimeLease.name == name,
            or_(RuntimeLease.owner == owner, RuntimeLease.expires_at <= now),
        )
        .values(owner=owner, heartbeat_at=now, expires_at=expiry)
    ).rowcount
    if changed:
        session.commit()
        return True
    session.rollback()
    session.add(RuntimeLease(name=name, owner=owner, heartbeat_at=now, expires_at=expiry))
    try:
        session.commit()
        return True
    except IntegrityError:
        session.rollback()
        return False
