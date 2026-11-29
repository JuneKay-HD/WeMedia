from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.task import TaskRead

WorkflowStageKey = Literal["text", "shots", "video", "audio", "final", "publish"]


class WorkflowAction(BaseModel):
    enabled: bool = False
    reason: str | None = None


class WorkflowActions(BaseModel):
    previous: WorkflowAction = Field(default_factory=WorkflowAction)
    next: WorkflowAction = Field(default_factory=WorkflowAction)
    reject: WorkflowAction = Field(default_factory=WorkflowAction)
    retry: WorkflowAction = Field(default_factory=WorkflowAction)


class WorkflowStage(BaseModel):
    key: str
    index: int
    label: str
    # pending|generating|waiting|ready|approved|rejected|blocked
    state: str
    status: str
    progress: dict = Field(default_factory=dict)
    actions: WorkflowActions = Field(default_factory=WorkflowActions)


class WorkflowShot(BaseModel):
    scene_id: str
    sequence: int
    narration: str = ""
    subtitle: str = ""
    image_prompt: str = ""
    motion_prompt: str = ""
    duration: int | None = None
    slot_seconds: float | None = None
    # missing|generating|ready|rejected|failed
    image_status: str
    image_hash: str | None = None
    clip_status: str | None = None
    clip_hash: str | None = None
    review_decision: str | None = None
    review_comment: str | None = None
    reviewed_at: datetime | None = None
    error: str | None = None
    error_code: str | None = None
    next_retry_at: str | None = None
    image_url: str | None = None
    clip_url: str | None = None


class WorkflowReviewRead(BaseModel):
    id: int
    stage: str
    decision: str
    shot_id: str | None = None
    object_kind: str | None = None
    object_hash: str | None = None
    comment: str | None = None
    actor_id: str | None = None
    reviewed_at: datetime


class WorkflowDetail(BaseModel):
    task: TaskRead
    content_kind: str
    status: str
    current_stage: str
    state_version: int
    can_operate: bool
    stages: list[WorkflowStage]
    shots: list[WorkflowShot]
    review_history: list[WorkflowReviewRead]
    errors: list[dict]
    updated_at: datetime


class WorkflowReviewRequest(BaseModel):
    stage: Literal["text", "shots", "video", "audio", "final"]
    decision: Literal["approve", "reject"]
    shot_id: str | None = Field(default=None, max_length=50)
    comment: str | None = Field(default=None, max_length=1000)
    expected_version: int | None = Field(default=None, ge=0)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=80)


class WorkflowStepRequest(BaseModel):
    stage: Literal["text", "shots", "video", "audio", "final"]
    expected_version: int | None = Field(default=None, ge=0)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=80)
    comment: str | None = Field(default=None, max_length=1000)
