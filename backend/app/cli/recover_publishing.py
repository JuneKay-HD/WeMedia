"""Recover expired publishing leases and drain pending outbox events.

Run from ``backend/``:
    .venv/Scripts/python.exe -m app.cli.recover_publishing WORKSPACE_ID
Safe to rerun: job state transitions are guarded and attempts are append-only.
"""

import argparse

from app.core.database import SessionLocal
from app.services.publishing.dispatcher import Dispatcher


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace_id", help="Workspace whose publish jobs should be recovered")
    args = parser.parse_args()
    with SessionLocal() as session:
        result = Dispatcher(session).tick(args.workspace_id)
        session.commit()
    print(result)


if __name__ == "__main__":
    main()
