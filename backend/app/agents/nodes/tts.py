from app.agents.state import ContentState
from app.schemas.task import TaskStatus
from app.services.narration import validate_narration
from app.services.speech import SpeechRequest, get_speech_provider


def tts_node(state: ContentState) -> dict:
    progress_callback = state.get("progress_callback")
    if progress_callback:
        progress_callback(TaskStatus.GENERATING_AUDIO.value, "tts")
    content = state["content"]
    narration = validate_narration(content, state.get("duration_seconds", 60))
    scenes = content.get("scenes") or []
    subtitles = [
        (scene.get("subtitle") or scene.get("narration") or "").strip()
        for scene in scenes
    ]
    subtitles = [item for item in subtitles if item] or [narration]
    provider = get_speech_provider()
    asset = provider.synthesize(
        SpeechRequest(
            task_id=state["task_id"],
            text=narration,
            subtitle_segments=subtitles,
            target_duration_seconds=state.get("duration_seconds", 60),
        )
    )
    return {
        "status": TaskStatus.GENERATING_AUDIO.value,
        "current_node": "tts",
        "audio_asset": asset,
    }
