import json

from app.agents.state import ContentState
from app.core.exceptions import ProviderResponseError
from app.schemas.content import GeneratedContent
from app.schemas.task import TaskStatus
from app.services.llm import get_llm_service
from app.services.narration import narration_character_limit, validate_narration


def writer_node(state: ContentState) -> dict:
    topic = state["topic"]
    target_length = state.get("target_length", 800)
    content_kind = state.get("content_kind", "short_video")
    duration_seconds = state.get("duration_seconds", 60)
    context = state.get("retrieved_context", [])
    references = list(
        {
            (item["title"], item["source"]): {
                "title": item["title"],
                "source": item["source"],
            }
            for item in context
        }.values()
    )
    prompt_context = [
        {
            "title": item["title"],
            "source": item["source"],
            "content": item["content"][:2000],
            "score": item["score"],
        }
        for item in context
    ]
    llm = get_llm_service()
    system_prompt = (
            "你是自媒体写作 Agent。根据策划和知识上下文生成原创中文文本。"
            "只返回 JSON，字段必须包含 title、alternative_titles、summary、tags、"
            "outline、body、narration、scenes、references。"
            "outline 是字符串数组，每项为一个章节标题，"
            "不要返回对象。scenes 是分镜数组，每项必须"
            "包含 sequence、narration、subtitle、visual_prompt；可选 first_frame_prompt"
            "描述该镜头首帧的主体、场景、构图、风格和画幅，可选 motion_prompt 描述该首帧"
            "如何运动、运镜方向和禁止变化的主体特征，缺失时由 visual_prompt 派生。"
            "references 中只能使用上下文"
            "真实提供的 title "
            "和 source；没有上下文时返回空数组。不要编造引用。"
    )
    if content_kind == "short_video":
        system_prompt += (
            f"短视频配音稿 narration 独立于正文 body，目标 {duration_seconds} 秒，"
            f"最多 {narration_character_limit(duration_seconds)} 个非空白字符（含标点）。"
            "scenes 每项的 narration 是该镜头对应的配音稿片段，按 sequence 顺序"
            "拼接后必须与总 narration 完全一致；subtitle 应与该片段对应。"
            "分镜画面只描述这一片段，不要把全文正文作为配音稿。"
        )
    user_data = {
        "topic": topic,
        "plan": state.get("plan", {}),
        "content_kind": content_kind,
        "knowledge_context": prompt_context,
        "target_length": target_length,
        "duration_seconds": duration_seconds,
    }
    response = None
    for attempt in range(3 if content_kind == "short_video" else 1):
        response = llm.generate_json(
            system_prompt=system_prompt,
            user_prompt=json.dumps(user_data, ensure_ascii=False),
        )
        if content_kind != "short_video":
            break
        try:
            validate_narration(response, duration_seconds)
            break
        except ProviderResponseError as exc:
            if attempt == 2:
                raise
            user_data["revision_feedback"] = str(exc)
    assert response is not None
    allowed_references = {(item["title"], item["source"]) for item in references}
    response["references"] = [
        reference
        for reference in response.get("references", [])
        if isinstance(reference, dict)
        and (reference.get("title"), reference.get("source")) in allowed_references
    ]
    response["provider"] = llm.provider_name
    content = GeneratedContent.model_validate(response).model_dump()
    return {
        "status": TaskStatus.WRITING.value,
        "current_node": "writer",
        "content": content,
    }


def review_gate_node(state: ContentState) -> dict:
    return {
        "status": TaskStatus.WAITING_FOR_TEXT_REVIEW.value,
        "current_node": "text_review",
    }
