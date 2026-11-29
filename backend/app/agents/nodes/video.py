from app.agents.state import ContentState
from app.schemas.task import TaskStatus
from app.services.movie import VideoRequest, get_video_provider


def video_node(state: ContentState) -> dict:
    progress_callback = state.get("progress_callback")
    if progress_callback:
        progress_callback(TaskStatus.GENERATING_VIDEO.value, "video")
    provider = get_video_provider()
    asset = provider.render(
        VideoRequest(
            task_id=state["task_id"],
            content=state["content"],
            audio_asset=state["audio_asset"],
        )
    )
    return {
        "status": TaskStatus.GENERATING_VIDEO.value,
        "current_node": "video",
        "video_asset": asset,
    }


def media_review_gate_node(_: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_MEDIA_REVIEW.value,
        "current_node": "media_review",
    }
