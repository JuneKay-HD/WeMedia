"""Celery worker entry point.

Run from ``backend/``:
    .venv/Scripts/python.exe -m app.cli.worker

Requires APP_BROKER_URL and Celery. Startup checks schema head and fails
explicitly when no broker is configured. Local development can run scheduler
without a broker instead.
"""

from __future__ import annotations

import argparse
import logging

from app.core.database import engine
from app.core.runtime import validate_runtime
from app.core.schema import assert_schema_ready
from app.workers.celery_app import TASK_QUEUES, get_celery_app

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", action="append", default=[], help="Queue to consume")
    parser.add_argument("--concurrency", type=int, default=None, help="Worker concurrency")
    parser.add_argument("--loglevel", default="INFO", help="Celery/Python log level")
    args = parser.parse_args()

    logging.basicConfig(level=getattr(logging, args.loglevel.upper(), logging.INFO))

    validate_runtime()
    assert_schema_ready(engine)
    app = get_celery_app()
    if app is None:
        raise SystemExit(
            "Standalone Worker requires APP_BROKER_URL and Celery; "
            "use scheduler for local development"
        )
    queues = args.queue or sorted({*TASK_QUEUES.values(), "dead_letter"})
    argv = [
        "worker",
        "--loglevel",
        args.loglevel,
        "--queues",
        ",".join(queues),
    ]
    if args.concurrency:
        argv += ["--concurrency", str(args.concurrency)]
    from uuid import uuid4

    from app.core.database import SessionLocal
    from app.services.heartbeat import heartbeat
    from app.services.runtime_leases import acquire

    owner = "worker-" + uuid4().hex

    def renew():
        with SessionLocal() as session:
            return acquire(session, owner, owner)

    renew()
    with heartbeat(renew):
        app.worker_main(argv)


if __name__ == "__main__":
    main()
