from app.core.exceptions import ProviderResponseError

# A conservative planning budget for Chinese speech, including punctuation.
NARRATION_CHARACTERS_PER_SECOND = 2


def narration_character_limit(duration_seconds: int) -> int:
    return max(1, duration_seconds * NARRATION_CHARACTERS_PER_SECOND)


def validate_narration(content: dict, duration_seconds: int) -> str:
    narration = (content.get("narration") or "").strip()
    if not narration:
        raise ProviderResponseError("短视频缺少配音稿 narration")
    length = len("".join(narration.split()))
    limit = narration_character_limit(duration_seconds)
    if length > limit:
        raise ProviderResponseError(
            f"配音稿约 {length} 字符，超过目标 {duration_seconds}s 的 {limit} 字符预算"
        )
    scenes = content.get("scenes") or []
    if not scenes:
        raise ProviderResponseError("短视频缺少分镜脚本")
    ordered = sorted(scenes, key=lambda scene: scene.get("sequence") or 0)
    scene_narration = "".join(str(scene.get("narration") or "") for scene in ordered)
    if "".join(scene_narration.split()) != "".join(narration.split()):
        raise ProviderResponseError("分镜旁白必须按顺序拼接成完整配音稿")
    return narration
