from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContentKind(StrEnum):
    ARTICLE = "article"
    IMAGE_POST = "image_post"
    SHORT_VIDEO = "short_video"


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    PLANNING = "PLANNING"
    RETRIEVING = "RETRIEVING"
    WRITING = "WRITING"
    WAITING_FOR_TEXT_REVIEW = "WAITING_FOR_TEXT_REVIEW"
    TEXT_REVISING = "TEXT_REVISING"
    AUDIO_QUEUED = "AUDIO_QUEUED"
    GENERATING_AUDIO = "GENERATING_AUDIO"
    GENERATING_VIDEO = "GENERATING_VIDEO"
    # Five-stage short-video review gates.
    GENERATING_FIRST_FRAMES = "GENERATING_FIRST_FRAMES"
    WAITING_FOR_SHOT_REVIEW = "WAITING_FOR_SHOT_REVIEW"
    WAITING_FOR_VIDEO_REVIEW = "WAITING_FOR_VIDEO_REVIEW"
    WAITING_FOR_AUDIO_REVIEW = "WAITING_FOR_AUDIO_REVIEW"
    GENERATING_FINAL = "GENERATING_FINAL"
    WAITING_FOR_FINAL_REVIEW = "WAITING_FOR_FINAL_REVIEW"
    WAITING_FOR_MEDIA_REVIEW = "WAITING_FOR_MEDIA_REVIEW"
    MEDIA_REVISION_REQUIRED = "MEDIA_REVISION_REQUIRED"
    # Kept so tasks created by the previous text MVP remain reviewable.
    WAITING_FOR_REVIEW = "WAITING_FOR_REVIEW"
    REVISION_REQUIRED = "REVISION_REQUIRED"
    # Image posts stop here after text approval until real images are uploaded
    # and reviewed; an image post must not be treated as publishable without them.
    WAITING_FOR_ASSETS = "WAITING_FOR_ASSETS"
    READY_TO_PUBLISH = "READY_TO_PUBLISH"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class TaskCreate(BaseModel):
    topic: str = Field(min_length=2, max_length=500)
    # Legacy clients omit the field; they continue to produce short videos.
    content_kind: ContentKind = ContentKind.SHORT_VIDEO
    target_platforms: list[str] = Field(default_factory=lambda: ["bilibili"])
    target_length: int = Field(default=800, ge=100, le=10_000)
    duration_seconds: int = Field(default=60, ge=5, le=600)
    style: str | None = Field(default="科技趋势解读", max_length=100)


def _public_asset(asset: dict | None) -> dict | None:
    if not isinstance(asset, dict):
        return asset
    return {
        key: value
        for key, value in asset.items()
        if key != "path" and not key.endswith("_path")
    }


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    topic: str
    content_kind: ContentKind
    target_platforms: list[str]
    target_length: int
    duration_seconds: int
    style: str | None
    status: TaskStatus
    current_node: str | None
    plan: dict | None
    retrieved_context: list[dict] | None
    content: dict | None
    shots: list[dict] | None
    audio_asset: dict | None
    video_source_asset: dict | None
    video_asset: dict | None
    errors: list[dict]
    review_decision: str | None
    review_comment: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def hide_filesystem_paths(self):
        """Browsers receive scoped media tokens, never server paths."""
        self.audio_asset = _public_asset(self.audio_asset)
        self.video_asset = _public_asset(self.video_asset)
        self.video_source_asset = _public_asset(self.video_source_asset)
        if self.shots is not None:
            self.shots = [
                {
                    **shot,
                    "image": _public_asset(shot.get("image")),
                    "clip": _public_asset(shot.get("clip")),
                }
                for shot in self.shots
            ]
        return self


class ReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=1000)


class RevisionCompleteRequest(BaseModel):
    comment: str | None = Field(default="人工修改完成", max_length=1000)


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    environment: str
    database: str
    llm_provider: str
    embedding_provider: str
    tts_provider: str
    tts_model: str
    image_provider: str
    image_model: str
    video_provider: str
    video_model: str
