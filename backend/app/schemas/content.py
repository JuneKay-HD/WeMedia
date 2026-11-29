from pydantic import BaseModel, Field, field_validator


class ContentPlan(BaseModel):
    angle: str
    audience: str
    platforms: list[str]
    content_format: str
    target_length: int = Field(ge=100, le=10_000)
    tone: str
    retrieval_queries: list[str] = Field(min_length=1, max_length=5)


class Reference(BaseModel):
    title: str
    source: str


class VideoScene(BaseModel):
    sequence: int = Field(ge=1)
    narration: str = Field(min_length=1)
    subtitle: str = Field(min_length=1)
    visual_prompt: str = Field(min_length=1)
    # Optional per-shot prompts. When absent the pipeline derives the first
    # frame prompt and the motion prompt from visual_prompt.
    first_frame_prompt: str | None = None
    motion_prompt: str | None = None
    # Per-shot media state. Empty means the shot has not been rendered yet;
    # populated values are written by the image/video nodes and read back on
    # resume so re-runs stay idempotent.
    duration_seconds: float | None = None
    image_path: str | None = None
    video_path: str | None = None
    image_content_hash: str | None = None
    video_content_hash: str | None = None
    audio_duration_seconds: float | None = None


class GeneratedContent(BaseModel):
    title: str
    alternative_titles: list[str] = Field(default_factory=list)
    summary: str
    tags: list[str] = Field(default_factory=list)
    outline: list[str] = Field(default_factory=list)
    body: str
    narration: str = ""
    scenes: list[VideoScene] = Field(default_factory=list)
    references: list[Reference] = Field(default_factory=list)
    provider: str

    @field_validator("outline", mode="before")
    @classmethod
    def normalize_outline_sections(cls, value):
        if not isinstance(value, list):
            return value
        return [
            item["section"] if isinstance(item, dict) and set(item) == {"section"} else item
            for item in value
        ]
