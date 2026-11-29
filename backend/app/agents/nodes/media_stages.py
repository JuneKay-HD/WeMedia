"""Staged short-video nodes.

Each node stops at a human gate. The runner chooses these nodes only for
providers that implement the staged render interface; legacy providers keep
the previous single-render pipeline.
"""

from app.agents.state import ContentState
from app.schemas.task import TaskStatus
from app.services.movie import VideoRequest, get_video_provider


def _request(state: ContentState) -> VideoRequest:
    return VideoRequest(
        task_id=state["task_id"],
        content=state.get("content") or {},
        audio_asset=state.get("audio_asset") or {},
    )


def _targets(state: ContentState):
    targets = state.get("shot_targets")
    return set(targets) if targets else None


def _drop_downstream() -> dict:
    return {"video_source_asset": None, "video_asset": None}


def first_frames_node(state: ContentState) -> dict:
    progress_callback = state.get("progress_callback")
    if progress_callback:
        progress_callback(TaskStatus.GENERATING_FIRST_FRAMES.value, "first_frames")
    provider = get_video_provider()
    update = provider.render_first_frames(
        _request(state),
        only_shots=_targets(state),
        force=bool(state.get("force_shots")),
    )
    return {
        "status": TaskStatus.GENERATING_FIRST_FRAMES.value,
        "current_node": "first_frames",
        "shots": update.get("shots") or [],
        **_drop_downstream(),
    }


def clips_node(state: ContentState) -> dict:
    progress_callback = state.get("progress_callback")
    if progress_callback:
        progress_callback(TaskStatus.GENERATING_VIDEO.value, "shots_video")
    provider = get_video_provider()
    update = provider.render_video(
        _request(state),
        only_shots=_targets(state),
        force=bool(state.get("force_clips")),
    )
    source_asset = {key: value for key, value in update.items() if key != "shots"}
    return {
        "status": TaskStatus.GENERATING_VIDEO.value,
        "current_node": "shots_video",
        "shots": update.get("shots") or [],
        "video_source_asset": source_asset,
        "video_asset": None,
    }


def final_mux_node(state: ContentState) -> dict:
    progress_callback = state.get("progress_callback")
    if progress_callback:
        progress_callback(TaskStatus.GENERATING_FINAL.value, "final")
    provider = get_video_provider()
    asset = provider.mux_final(_request(state))
    return {
        "status": TaskStatus.GENERATING_FINAL.value,
        "current_node": "final",
        "video_asset": asset,
    }


def shot_review_gate_node(_: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_SHOT_REVIEW.value,
        "current_node": "shot_review",
    }


def video_review_gate_node(_: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_VIDEO_REVIEW.value,
        "current_node": "video_review",
    }


def audio_review_gate_node(_: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_AUDIO_REVIEW.value,
        "current_node": "audio_review",
    }


def final_review_gate_node(_: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_FINAL_REVIEW.value,
        "current_node": "final_review",
    }
