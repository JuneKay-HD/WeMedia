"""Publishing adapters.

Adapter contract:
- ``submit(job_context)`` performs the external publish step and returns a
  ``SubmitResult``. No adapter performs simulation; assisted mode produces a
  hand-off receipt and never creates an external publish fact.
- Adapters NEVER mark a job PUBLISHED; they return receipts and the job
  service decides state transitions.
"""

from dataclasses import dataclass

from pydantic import BaseModel

from app.models.publish_hub import PublishJob
from app.models.publishing import ContentVariant, PlatformAccount


class SubmitResult(BaseModel):
    # accepted: submitted to the platform, awaiting confirmation
    # published: platform confirmed publication synchronously
    # handoff_ready: assisted adapter prepared manual hand-off instructions
    outcome: str  # accepted|published|handoff_ready|auth_required
    external_post_id: str | None = None
    external_url: str | None = None
    receipt: dict = {}
    error: str | None = None
    # retryable errors (rate limit, network) allow automatic retry
    retryable: bool = False
    retry_after_seconds: int | None = None


@dataclass
class JobContext:
    job: PublishJob
    variant: ContentVariant
    account: PlatformAccount


class PublishAdapter:
    mode: str = "base"
    # Set to True only when the adapter implements a verified query endpoint.
    # Reconciliation without query support goes to manual action instead of
    # blindly re-submitting an ambiguous request.
    query_supported: bool = False

    def submit(self, context: JobContext) -> SubmitResult:  # pragma: no cover
        raise NotImplementedError

    def query(self, context: JobContext, remote_id: str) -> SubmitResult:  # pragma: no cover
        raise NotImplementedError
