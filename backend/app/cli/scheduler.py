"""Single-active scheduler loop.

Run from ``backend/``:
    .venv/Scripts/python.exe -m app.cli.scheduler

Safe to run repeatedly and against the same database as the API: outbox claims
and run/job leases are conditional updates. With no broker configured, the loop
executes outbox handlers in-process; with ``APP_BROKER_URL`` it relays to the
broker for the Celery workers.
"""

import argparse
import time
from uuid import uuid4

from app.core.config import get_settings
from app.core.database import SessionLocal, engine
from app.core.runtime import validate_runtime
from app.core.schema import assert_schema_ready
from app.services.runtime_leases import acquire
from app.workers.scheduler import scheduler_tick


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run one tick and exit")
    parser.add_argument("--interval", type=int, default=None, help="Poll seconds")
    args = parser.parse_args()

    validate_runtime()
    assert_schema_ready(engine)
    owner = "scheduler-" + uuid4().hex
    interval = args.interval or get_settings().app_scheduler_poll_seconds
    while True:
        with SessionLocal() as session:
            result = (
                scheduler_tick(session) if acquire(session, "scheduler", owner) else {"standby": 1}
            )
        print(result)
        if args.once:
            return
        time.sleep(interval)


if __name__ == "__main__":
    main()
