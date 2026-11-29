"""Translate provider failures into messages safe to show in task status."""

import re

from app.core.exceptions import ProviderRateLimitError, ProviderResponseError

_RATE_LIMIT_MARKERS = ("throttl", "ratequota", "rate_quota", "rate limit", "too many requests")
_STATUS_PATTERN = re.compile(r'(?:status_code["\']?\s*[:=]\s*|HTTP\s+)(\d{3})')


def is_rate_limit(*, status_code: int | None, code: str = "", message: str = "") -> bool:
    details = f"{code} {message}".lower()
    return status_code == 429 or any(marker in details for marker in _RATE_LIMIT_MARKERS)


def retry_after_seconds(headers) -> float | None:
    if not headers:
        return None
    try:
        value = headers.get("retry-after") or headers.get("Retry-After")
    except AttributeError:
        return None
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def model_error_message(
    capability: str, *, status_code: int | None = None, code: str = "", message: str = ""
) -> str:
    details = f"{code} {message}".lower()
    if status_code == 402 or any(
        marker in details for marker in ("quota", "billing", "balance", "arrearage", "insufficient")
    ):
        return f"{capability} API 额度不足，请检查账号余额、计费状态和模型权限。"
    if status_code == 429:
        return f"{capability} API 请求过于频繁，请稍后重试或检查服务商限流。"
    if status_code == 408 or "timeout" in details:
        return f"{capability} API 生成超时，请稍后重试或检查服务商状态。"
    if status_code == 401:
        return f"{capability} API 鉴权失败（HTTP 401），请检查 API Key 与接口区域是否匹配。"
    if status_code == 403:
        return f"{capability} 模型访问被拒绝（HTTP 403），请检查模型开通、API Key 权限及所属区域。"
    if status_code == 404 or "model_not_found" in details:
        return f"{capability} 模型名称或接口地址无效，请检查环境配置。"
    suffix = f"（HTTP {status_code}）" if status_code else ""
    return f"{capability} API 调用失败{suffix}，请检查服务商状态和运行日志。"


def sanitized_provider_error(
    capability: str, exc: Exception
) -> ProviderResponseError:
    """Wrap an SDK exception without echoing request ids, URLs or raw payloads."""
    details = str(exc)
    status_match = _STATUS_PATTERN.search(details)
    status_code = int(status_match.group(1)) if status_match else None
    if is_rate_limit(status_code=status_code, message=details):
        return ProviderRateLimitError(
            model_error_message(capability, status_code=429, message=""),
            status_code=429,
        )
    lowered = details.lower()
    if "url error" in lowered or ("invalidparameter" in lowered and "url" in lowered):
        return ProviderResponseError(
            f"{capability} API 任务创建失败：图片或素材 URL 不可访问，"
            "请检查媒体上传配置后重试。"
        )
    message = model_error_message(
        capability, status_code=status_code, code="", message=""
    )
    return ProviderResponseError(message)
