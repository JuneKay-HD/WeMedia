"""Outbox event envelope (design v1).

Events carry only ids and routing metadata; workers load the authoritative
parameters from the database. The payload is a plain dict, never an execution
context (no clients, sessions or callables).
"""

from datetime import datetime

from pydantic import BaseModel, Field

EVENT_TYPES = {
    "workflow.run.requested",
    "publish.job.due",
    "publish.job.reconcile_requested",
    "analytics.sync.requested",
    "task.status.changed",
    "publish.job.updated",
}

# event_type -> default queue. Unknown types never get a default queue.
QUEUE_BY_TYPE: dict[str, str] = {
    "workflow.run.requested": "content",
    "publish.job.due": "publishing",
    "publish.job.reconcile_requested": "publishing",
    "analytics.sync.requested": "analytics",
    "task.status.changed": "content",
    "publish.job.updated": "publishing",
}


class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: int = 1
    workspace_id: str
    aggregate_id: str
    aggregate_version: int = 0
    occurred_at: datetime
    trace_id: str | None = None
    payload: dict = Field(default_factory=dict)

    def queue_name(self) -> str | None:
        return QUEUE_BY_TYPE.get(self.event_type)
