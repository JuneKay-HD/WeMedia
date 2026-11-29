"""Classify upstream CLI results conservatively.

A zero exit code only proves the CLI finished; it is not platform evidence of
publication. When no external post id/url can be parsed we stop at
NEEDS_MANUAL_ACTION so a human checks the creator center. Unknown failures
after submission stay RECONCILING and are never re-submitted automatically.
"""

import hashlib
import re
from dataclasses import dataclass, field

# Auth detection must be specific: upstream DEBUG logs can contain the word
# "cookie" while the actual failure is a validation/schedule error.
_AUTH_PATTERNS = (
    re.compile(r"cookie\s*(?:文件)?\s*(?:不存在|已失效|已过期|过期|失效)", re.I),
    re.compile(r"cookie\s+(?:is\s+)?(?:missing|expired|invalid)", re.I),
    re.compile(r"(?:session|cookie)\s+(?:has\s+)?expired", re.I),
    re.compile(
        r"(?:not\s+logged\s+in|login\s+required|sign[- ]?in\s+required|"
        r"please\s+log\s*in|authentication\s+required|unauthorized)",
        re.I,
    ),
    re.compile(r"请登录|登录失效|登录过期|扫码登录|二维码|验证码"),
)
_BROWSER_CLOSED_PATTERNS = (
    re.compile(r"target page, context or browser has been closed", re.I),
    re.compile(r"browser has been closed", re.I),
    re.compile(r"target closed", re.I),
    re.compile(r"page\.wait_for:.*closed", re.I),
)
_UPLOAD_FAILED_PATTERNS = (
    re.compile(r"视频上传连续失败"),
    re.compile(r"检测到上传失败"),
)
_SCHEDULE_PATTERNS = (
    re.compile(r"定时发布时间必须晚于当前时间"),
    re.compile(r"定时发布时间"),
    re.compile(r"排期(?:时间)?(?:必须|不能|错误|无效|已过)"),
    re.compile(
        r"(?:scheduled?|schedule)\s+(?:time|date).{0,50}"
        r"(?:later|future|past|invalid|earlier)",
        re.I,
    ),
)
_VALIDATION_MARKERS = (
    "file not found",
    "not a file",
    "invalid",
    "unsupported format",
    "title",
    "tag",
    "thumbnail",
    "size",
    "format",
    "schedule",
    "参数",
    "文件不存在",
    "标题",
    "标签",
    "封面",
    "格式",
    "排期",
)
_ID_PATTERNS = {
    "bilibili": re.compile(r"BV[0-9A-Za-z]{10}"),
    "douyin": re.compile(r"(?:douyin\.com/video/|modal_id=)(\d{5,})"),
    "xiaohongshu": re.compile(
        r"xiaohongshu\.com/(?:explore|discovery/item)/([0-9A-Za-z]+)"
    ),
}
_URL_TEMPLATES = {
    "bilibili": "https://www.bilibili.com/video/{id}",
    "douyin": "https://www.douyin.com/video/{id}",
    "xiaohongshu": "https://www.xiaohongshu.com/explore/{id}",
}


def redact_text(text: str, limit: int = 500) -> str:
    text = re.sub(
        r"(?i)(cookie|token|session|password|secret)=([^&\s;]+)",
        r"\1=[REDACTED]",
        text,
    )
    text = re.sub(r"(?i)(Bearer\s+)[^\s]+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)(code|验证码)\s*[:：=]\s*\d+", r"\1=[REDACTED]", text)
    text = re.sub(r"https?://[^\s]*(?:Signature|OSSAccessKeyId)=[^\s]+", "[URL]", text)
    return text[-limit:]


def output_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


@dataclass(frozen=True)
class ExecutionOutcome:
    status: str
    external_post_id: str | None = None
    external_url: str | None = None
    error: str | None = None
    evidence: dict = field(default_factory=dict)


def _extract_post(platform: str, text: str) -> tuple[str | None, str | None]:
    pattern = _ID_PATTERNS.get(platform)
    if pattern is None:
        return None, None
    match = pattern.search(text)
    if not match:
        return None, None
    external_id = match.group(0) if platform == "bilibili" else match.group(1)
    return external_id, _URL_TEMPLATES[platform].format(id=external_id)


def classify_failure(platform: str, text: str, *, timed_out: bool) -> ExecutionOutcome:
    lowered = text.lower()
    evidence = {
        "upstream": "social-auto-upload",
        "platform": platform,
        "exit_code": None,
        "timed_out": timed_out,
        "output_sha256": output_digest(text),
        "output_tail": redact_text(text),
    }
    if timed_out:
        return ExecutionOutcome(
            "RECONCILING",
            error="上游发布命令超时；结果未知，请先核对原作品，禁止自动重投",
            evidence={**evidence, "kind": "timeout"},
        )
    # A closed browser is not a validation rejection: the run was interrupted
    # after the job had already been reported SUBMITTING, so the platform
    # result is unknown and must be reconciled before any retry.
    if any(pattern.search(text) for pattern in _BROWSER_CLOSED_PATTERNS):
        return ExecutionOutcome(
            "RECONCILING",
            error=(
                "本机浏览器在投稿过程中被关闭或崩溃；结果未知。"
                "请先核对原作品，发布过程中不要关闭浏览器或停止 runner"
            ),
            evidence={**evidence, "kind": "browser_closed"},
        )
    # The page itself rejected the upload before submission. This is not a
    # title/tag/format validation error; the diagnostics (progress, network,
    # screenshot) hold the actual cause.
    if any(pattern.search(text) for pattern in _UPLOAD_FAILED_PATTERNS):
        return ExecutionOutcome(
            "FAILED",
            error=(
                "抖音页面持续判定视频上传/解析失败；请查看上传失败截图和网络诊断，"
                "不要只核对标题或格式"
            ),
            evidence={**evidence, "kind": "upload_failed"},
        )
    # A precise schedule rejection wins over unrelated cookie/debug log lines.
    if any(pattern.search(text) for pattern in _SCHEDULE_PATTERNS):
        return ExecutionOutcome(
            "FAILED",
            error=(
                "上游拒绝定时发布时间（必须晚于当前时间）。抖音一键发布只支持立即发布；"
                "请核对原作品后重新确认并生成新的立即发布计划"
            ),
            evidence={**evidence, "kind": "schedule_invalid"},
        )
    if any(pattern.search(text) for pattern in _AUTH_PATTERNS):
        return ExecutionOutcome(
            "AUTH_REQUIRED",
            error="上游登录会话失效或需要人工验证；请在可见官方页面完成登录后重试",
            evidence={**evidence, "kind": "auth"},
        )
    if any(marker in lowered for marker in _VALIDATION_MARKERS):
        return ExecutionOutcome(
            "FAILED",
            error="上游在提交前拒绝了参数/素材；请核对标题、标签、文件格式和大小",
            evidence={**evidence, "kind": "validation"},
        )
    return ExecutionOutcome(
        "RECONCILING",
        error="上游命令失败但无法确认是否已提交；请先核对原作品，禁止自动重投",
        evidence={**evidence, "kind": "unknown"},
    )


def parse_outcome(
    platform: str,
    *,
    returncode: int,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
) -> ExecutionOutcome:
    text = f"{stdout}\n{stderr}".strip()
    external_id, external_url = _extract_post(platform, text)
    evidence = {
        "upstream": "social-auto-upload",
        "platform": platform,
        "exit_code": returncode,
        "timed_out": timed_out,
        "output_sha256": output_digest(text),
        "output_tail": redact_text(text),
    }
    if timed_out:
        outcome = classify_failure(platform, text, timed_out=True)
        if external_id:
            return ExecutionOutcome(
                "RECONCILING",
                external_post_id=external_id,
                external_url=external_url,
                error="命令超时但输出中出现作品 ID；请先核验原作品",
                evidence={**outcome.evidence, "kind": "timeout_with_post_id"},
            )
        return outcome
    if returncode != 0:
        outcome = classify_failure(platform, text, timed_out=False)
        if external_id:
            return ExecutionOutcome(
                "RECONCILING",
                external_post_id=external_id,
                external_url=external_url,
                error="命令非零退出但输出中出现作品 ID；请先核验原作品",
                evidence={
                    **outcome.evidence,
                    "kind": "non_zero_with_post_id",
                    "exit_code": returncode,
                },
            )
        return ExecutionOutcome(
            outcome.status,
            error=outcome.error,
            evidence={**outcome.evidence, "exit_code": returncode},
        )
    if external_id:
        return ExecutionOutcome(
            "SUBMITTED",
            external_post_id=external_id,
            external_url=external_url,
            evidence={**evidence, "kind": "cli_output_post_id"},
        )
    return ExecutionOutcome(
        "NEEDS_MANUAL_ACTION",
        error=(
            "上游 CLI 返回成功，但没有提供外部作品 ID/URL；"
            "请在官方创作中心核对作品并回填，不能据此判定已公开"
        ),
        evidence={**evidence, "kind": "success_without_post_id"},
    )
