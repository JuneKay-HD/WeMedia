from collections.abc import Callable
from typing import TypedDict


class ContentState(TypedDict, total=False):
    task_id: str
    topic: str
    workspace_id: str | None
    target_platforms: list[str]
    target_length: int
    style: str | None
    content_kind: str
    plan: dict
    retrieved_context: list[dict]
    content: dict
    duration_seconds: int
    shots: list[dict]
    shot_targets: list[str]
    force_shots: bool
    force_clips: bool
    audio_asset: dict
    video_source_asset: dict
    video_asset: dict
    status: str
    current_node: str
    errors: list[dict]
    adopted_insights: list[dict]
    creator_preferences: dict
    progress_callback: Callable[[str, str], None]
