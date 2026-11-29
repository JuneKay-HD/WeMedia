"""Local provider capability detection.

Only configuration and local dependency checks live here. No provider SDK is
imported and no paid model is called.
"""

import shutil

from app.core.config import Settings, get_settings
from app.schemas.capabilities import ProviderCapability

_ALL_CONTENT_KINDS = ["article", "image_post", "short_video"]
_MEDIA_CONTENT_KINDS = ["short_video"]


def _llm(settings: Settings) -> ProviderCapability:
    provider = settings.app_llm_provider
    if provider == "":
        return ProviderCapability(
            name="llm",
            provider=provider,
            configured=False,
            executable=False,
            reason_code="disabled",
            reason="未配置 LLM Provider",
            content_kinds=[],
        )
    if provider == "mock":
        return ProviderCapability(
            name="llm",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="mock_unsupported",
            reason="mock 已移除，请配置真实 Provider",
            content_kinds=[],
        )
    if provider not in {"deepseek", "openai_compatible"}:
        return ProviderCapability(
            name="llm",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="unknown_provider",
            reason=f"未知 LLM Provider：{provider}",
            content_kinds=[],
        )
    if not settings.app_llm_api_key:
        return ProviderCapability(
            name="llm",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="missing_key",
            reason="缺少 APP_LLM_API_KEY",
            content_kinds=[],
        )
    if not settings.app_llm_model.strip() or settings.app_llm_model == "your-chat-model":
        return ProviderCapability(
            name="llm",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="missing_model",
            reason="APP_LLM_MODEL 未配置真实模型",
            content_kinds=[],
        )
    return ProviderCapability(
        name="llm",
        provider=provider,
        configured=True,
        executable=True,
        reason_code="ok",
        reason="",
        content_kinds=_ALL_CONTENT_KINDS,
    )


def _embedding(settings: Settings) -> ProviderCapability:
    provider = settings.app_embedding_provider
    if provider == "":
        return ProviderCapability(
            name="embedding",
            provider=provider,
            configured=False,
            executable=False,
            reason_code="disabled",
            reason="未配置 Embedding Provider",
            content_kinds=[],
        )
    if provider == "mock":
        return ProviderCapability(
            name="embedding",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="mock_unsupported",
            reason="mock 已移除，请配置真实 Provider",
            content_kinds=[],
        )
    if provider != "openai_compatible":
        return ProviderCapability(
            name="embedding",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="unknown_provider",
            reason=f"未知 Embedding Provider：{provider}",
            content_kinds=[],
        )
    if not settings.app_embedding_api_key:
        return ProviderCapability(
            name="embedding",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="missing_key",
            reason="缺少 APP_EMBEDDING_API_KEY",
            content_kinds=[],
        )
    if (
        not settings.app_embedding_model.strip()
        or settings.app_embedding_model == "your-embedding-model"
    ):
        return ProviderCapability(
            name="embedding",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="missing_model",
            reason="APP_EMBEDDING_MODEL 未配置真实模型",
            content_kinds=[],
        )
    return ProviderCapability(
        name="embedding",
        provider=provider,
        configured=True,
        executable=True,
        reason_code="ok",
        reason="",
        content_kinds=_ALL_CONTENT_KINDS,
    )


def _tts(settings: Settings) -> ProviderCapability:
    provider = settings.app_tts_provider
    if provider == "":
        return ProviderCapability(
            name="tts",
            provider=provider,
            configured=False,
            executable=False,
            reason_code="disabled",
            reason="未配置 TTS Provider",
            content_kinds=[],
        )
    if provider == "mock":
        return ProviderCapability(
            name="tts",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="mock_unsupported",
            reason="mock 已移除，请配置真实 Provider",
            content_kinds=[],
        )
    if provider == "dashscope":
        if not settings.dashscope_api_key:
            return ProviderCapability(
                name="tts",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_key",
                reason="缺少 DASHSCOPE_API_KEY",
                content_kinds=[],
            )
        if not settings.app_tts_model.strip():
            return ProviderCapability(
                name="tts",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_model",
                reason="APP_TTS_MODEL 未配置模型名称",
                content_kinds=[],
            )
        return ProviderCapability(
            name="tts",
            provider=provider,
            configured=True,
            executable=True,
            reason_code="ok",
            reason="",
            content_kinds=_MEDIA_CONTENT_KINDS,
        )
    if provider == "cosyvoice":
        return ProviderCapability(
            name="tts",
            provider=provider,
            configured=True,
            executable=True,
            reason_code="ok",
            reason="",
            content_kinds=_MEDIA_CONTENT_KINDS,
        )
    return ProviderCapability(
        name="tts",
        provider=provider,
        configured=True,
        executable=False,
        reason_code="unknown_provider",
        reason=f"未知 TTS Provider：{provider}",
        content_kinds=[],
    )


def _image(settings: Settings) -> ProviderCapability:
    provider = settings.app_image_provider
    if provider == "":
        return ProviderCapability(
            name="image",
            provider=provider,
            configured=False,
            executable=False,
            reason_code="disabled",
            reason="未配置 Image Provider（逐镜头首帧需要文生图）",
            content_kinds=[],
        )
    if provider == "mock":
        return ProviderCapability(
            name="image",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="mock_unsupported",
            reason="mock 已移除，请配置真实 Provider",
            content_kinds=[],
        )
    if provider == "dashscope":
        if not settings.dashscope_api_key:
            return ProviderCapability(
                name="image",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_key",
                reason="缺少 DASHSCOPE_API_KEY",
                content_kinds=[],
            )
        if not settings.app_image_model.strip():
            return ProviderCapability(
                name="image",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_model",
                reason="APP_IMAGE_MODEL 未配置模型名称",
                content_kinds=[],
            )
        return ProviderCapability(
            name="image",
            provider=provider,
            configured=True,
            executable=True,
            reason_code="ok",
            reason="",
            content_kinds=_MEDIA_CONTENT_KINDS,
        )
    return ProviderCapability(
        name="image",
        provider=provider,
        configured=True,
        executable=False,
        reason_code="unknown_provider",
        reason=f"未知 Image Provider：{provider}",
        content_kinds=[],
    )


def _video(settings: Settings) -> ProviderCapability:
    provider = settings.app_video_provider
    if provider == "":
        return ProviderCapability(
            name="video",
            provider=provider,
            configured=False,
            executable=False,
            reason_code="disabled",
            reason="未配置 Video Provider",
            content_kinds=[],
        )
    if provider == "mock":
        return ProviderCapability(
            name="video",
            provider=provider,
            configured=True,
            executable=False,
            reason_code="mock_unsupported",
            reason="mock 已移除，请配置真实 Provider",
            content_kinds=[],
        )
    if provider == "dashscope":
        if not settings.dashscope_api_key:
            return ProviderCapability(
                name="video",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_key",
                reason="缺少 DASHSCOPE_API_KEY",
                content_kinds=[],
            )
        if not settings.app_video_model.strip():
            return ProviderCapability(
                name="video",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_model",
                reason="APP_VIDEO_MODEL 未配置模型名称",
                content_kinds=[],
            )
        return ProviderCapability(
            name="video",
            provider=provider,
            configured=True,
            executable=True,
            reason_code="ok",
            reason="",
            content_kinds=_MEDIA_CONTENT_KINDS,
        )
    if provider == "ffmpeg":
        if shutil.which(settings.app_ffmpeg_binary) is None:
            return ProviderCapability(
                name="video",
                provider=provider,
                configured=True,
                executable=False,
                reason_code="missing_binary",
                reason=f"找不到 FFmpeg：{settings.app_ffmpeg_binary}",
                content_kinds=[],
            )
        return ProviderCapability(
            name="video",
            provider=provider,
            configured=True,
            executable=True,
            reason_code="ok",
            reason="",
            content_kinds=_MEDIA_CONTENT_KINDS,
        )
    return ProviderCapability(
        name="video",
        provider=provider,
        configured=True,
        executable=False,
        reason_code="unknown_provider",
        reason=f"未知 Video Provider：{provider}",
        content_kinds=[],
    )


def get_provider_capabilities(settings: Settings | None = None) -> list[ProviderCapability]:
    settings = settings or get_settings()
    return [
        _llm(settings),
        _embedding(settings),
        _tts(settings),
        _image(settings),
        _video(settings),
    ]
