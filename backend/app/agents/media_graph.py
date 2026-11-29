from app.agents.nodes import (
    audio_review_gate_node,
    clips_node,
    final_mux_node,
    final_review_gate_node,
    first_frames_node,
    media_review_gate_node,
    shot_review_gate_node,
    tts_node,
    video_node,
    video_review_gate_node,
)
from app.agents.pipeline import build_linear_pipeline

# Legacy single-render pipeline for providers without staged rendering.
MEDIA_AGENT_PIPELINE = (
    ("tts", tts_node),
    ("video", video_node),
    ("media_review_gate", media_review_gate_node),
)

# Staged pipelines: every run ends at one human gate.
MEDIA_PREPARE_PIPELINE = (
    ("tts", tts_node),
    ("first_frames", first_frames_node),
    ("shot_review_gate", shot_review_gate_node),
)
MEDIA_SHOTS_PIPELINE = (
    ("first_frames", first_frames_node),
    ("shot_review_gate", shot_review_gate_node),
)
MEDIA_VIDEO_PIPELINE = (
    ("clips", clips_node),
    ("video_review_gate", video_review_gate_node),
)
# Regenerating narration can change its duration (and therefore the shot
# timeline), so the pictures are re-planned and only genuinely changed clips
# are paid for again before the audio gate.
MEDIA_AUDIO_PIPELINE = (
    ("tts", tts_node),
    ("first_frames", first_frames_node),
    ("clips", clips_node),
    ("audio_review_gate", audio_review_gate_node),
)
MEDIA_FINAL_PIPELINE = (
    ("final_mux", final_mux_node),
    ("final_review_gate", final_review_gate_node),
)

media_graph = build_linear_pipeline(MEDIA_AGENT_PIPELINE)
