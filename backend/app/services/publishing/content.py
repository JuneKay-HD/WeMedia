"""Condensed publish copy derived from the script, never the full draft.

The publish confirmation page shows one short, platform-sized summary per
target. The full article/narration stays in the task; only the condensed copy
is frozen into a variant and handed to assisted publishing.
"""

import re

_PLATFORM_LIMITS: dict[str, tuple[int, int]] = {
    # platform: (title_limit, body_limit)
    "xiaohongshu": (20, 1_000),
    "douyin": (55, 500),
    "bilibili": (80, 2_000),
    "weibo": (80, 2_000),
    "zhihu": (80, 3_000),
    "kuaishou": (30, 500),
}

DEFAULT_LIMITS = (80, 2_000)


def condense(text: str, limit: int) -> str:
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if not normalized:
        return ""
    if len(normalized) <= limit:
        return normalized
    cut = normalized[:limit]
    for separator in ("。", "！", "？", "；", ". ", "，", ", "):
        boundary = cut.rfind(separator)
        if boundary >= max(1, int(limit * 0.5)):
            return cut[: boundary + len(separator)].strip()
    return cut.rstrip("，,、 ") + "…"


def condensed_payload(task, platform: str) -> dict:
    content = task.content or {}
    title_limit, body_limit = _PLATFORM_LIMITS.get(platform, DEFAULT_LIMITS)
    title = content.get("title") or task.topic or ""
    summary = str(content.get("summary") or "").strip()
    source = summary or content.get("body") or content.get("narration") or ""
    body = condense(source, body_limit)
    tags = [
        str(tag).strip()
        for tag in (content.get("tags") or [])
        if str(tag).strip()
    ][:8]
    return {
        "title": condense(title, title_limit),
        "body": body,
        "summary": condense(summary or body, min(body_limit, 300)),
        "tags": tags,
        "content_kind": task.content_kind,
        "source": "script_summary",
    }
