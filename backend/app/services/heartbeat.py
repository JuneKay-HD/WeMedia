"""Renew leases on a separate session while external work is in flight."""
import logging
from contextlib import contextmanager
from threading import Event, Thread

from sqlalchemy.exc import OperationalError

logger = logging.getLogger(__name__)
TRANSIENT_HEARTBEAT_RETRIES = 10


def _safe_error(exc: Exception) -> str:
    """Avoid logging SQL text/parameters (lease tokens) from SQLAlchemy."""
    original = getattr(exc, "orig", None)
    return str(original or exc.__class__.__name__)


@contextmanager
def heartbeat(renew, *, interval=30):
    stop, lost = Event(), Event()
    def loop():
        transient_failures = 0
        while not stop.wait(interval):
            try:
                if not renew():
                    lost.set()
                    return
                transient_failures = 0
            except OperationalError as exc:
                # SQLite "database is locked" is transient: another node/
                # request is writing. Retry briefly instead of killing the
                # lease heartbeat. WAL + busy_timeout normally prevents this.
                transient_failures += 1
                # The first few retries are normal write contention; only
                # escalate to WARNING after repeated attempts.
                log = (
                    logger.warning
                    if transient_failures >= 3
                    else logger.info
                )
                log(
                    'Lease heartbeat database busy (%s/%s): %s',
                    transient_failures,
                    TRANSIENT_HEARTBEAT_RETRIES,
                    _safe_error(exc),
                )
                if transient_failures >= TRANSIENT_HEARTBEAT_RETRIES:
                    lost.set()
                    logger.error('Lease heartbeat lost after repeated database locks')
                    return
                if stop.wait(min(2.0, interval)):
                    return
            except Exception as exc:
                lost.set()
                logger.error('Lease heartbeat failed: %s', _safe_error(exc))
                return
    thread = Thread(target=loop, daemon=True)
    thread.start()
    try:
        yield lost
    finally:
        stop.set()
        thread.join(timeout=2)
