"""Asset intake, listing, review and download schemas."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    task_id: str
    revision: int
    kind: str
    mime_type: str
    size_bytes: int
    width: int | None
    height: int | None
    duration_seconds: float | None
    audio_present: bool | None
    source: str
    lifecycle: str
    license_note: str | None
    review_status: str
    is_mock: bool
    created_at: datetime


class AssetReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=1000)


class AssetUploadResult(AssetRead):
    pass
