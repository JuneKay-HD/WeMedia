"""In-process dispatcher: claims due jobs and runs them.

The broker/relay and the scheduler call the same functions; the outbox
guarantees at-least-once delivery so losing a message only delays a job —
re-dispatching is idempotent because claim() atomically moves QUEUED ->
VALIDATING and a second claimer loses the conditional UPDATE.
"""

import logging

from sqlalchemy.orm import Session

from app.models.publish_hub import PublishJob
from app.services.publishing.jobs import JobError, JobService

logger = logging.getLogger(__name__)


class Dispatcher:
    def __init__(self, session: Session, owner: str = "dispatcher") -> None:
        self.session = session
        self.jobs = JobService(session, owner=owner)

    def recover(self, workspace_id: str) -> int:
        return self.jobs.recover_expired_leases(workspace_id)

    def queue_due_jobs(self, workspace_id: str, *, limit: int = 100) -> int:
        """SCHEDULED/RETRY_WAIT -> QUEUED when due; safe to call every tick."""
        return self.jobs.queue_due_jobs(workspace_id, limit=limit)

    def run_due_jobs(self, workspace_id: str, *, limit: int = 20) -> list[PublishJob]:
        """Claim due QUEUED jobs and run them; returns processed jobs."""
        processed: list[PublishJob] = []
        self.jobs.queue_due_jobs(workspace_id)
        for job in self.jobs.due_jobs(workspace_id, limit=limit):
            claimed = self.jobs.claim(job.id, worker_id=self.jobs.owner)
            if claimed is None:
                continue  # another worker won the race
            try:
                processed.append(self.jobs.run_job(claimed))
            except JobError as exc:
                logger.info("Job %s skipped: %s", job.id, exc.code)
        return processed

    def tick(self, workspace_id: str) -> dict[str, int]:
        recovered = self.recover(workspace_id)
        queued = self.queue_due_jobs(workspace_id)
        jobs = self.run_due_jobs(workspace_id)
        return {"recovered": recovered, "queued": queued, "jobs": len(jobs)}
