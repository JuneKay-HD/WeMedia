"""Per-shot first-frame image generation.

One text-to-image call per storyboard shot. The generated frame is validated
(format, dimensions, decodability) and stored under the task directory so the
later image-to-video call can reference a real file rather than a text prompt.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    ProviderConfigurationError,
    ProviderRateLimitError,
    ProviderResponseError,
)
from app.services.artifact_store import ArtifactStore
from app.services.asset_validation import (
    AssetValidationError,
    limit_for,
    probe_asset,
)
from app.services.provider_errors import (
    is_rate_limit,
    model_error_message,
    retry_after_seconds,
    sanitized_provider_error,
)

# DashScope text-to-image accepts "宽*高" pixel sizes. 16:9 is the default
# aspect for short video, so the size follows APP_VIDEO_RATIO.
_RATIO_SIZES: dict[str, str] = {
    "16:9": "1280*720",
    "9:16": "720*1280",
    "1:1": "1024*1024",
    "4:3": "1152*864",
    "3:4": "864*1152",
}


@dataclass(frozen=True)
class ImageRequest:
    task_id: str
    filename: str
    prompt: str
    scene_id: str = ""
    sequence: int = 0


class ImageProvider(Protocol):
    provider_name: str

    def generate(self, request: ImageRequest) -> dict: ...


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def size_for_ratio(ratio: str) -> str:
    return _RATIO_SIZES.get(ratio.strip(), _RATIO_SIZES["16:9"])


class DashScopeImageProvider:
    """DashScope text-to-image adapter (Wanxiang / Qwen-Image families)."""

    provider_name = "dashscope"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        size: str = "1280*720",
        prompt_extend: bool = True,
        watermark: bool = False,
        timeout_seconds: float = 180.0,
        store: ArtifactStore | None = None,
        image_synthesis: Any | None = None,
        multimodal_synthesis: Any | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        if not model or not model.strip():
            raise ProviderConfigurationError("APP_IMAGE_MODEL must name a real image model")
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is required for DashScope Image")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.size = size
        self.prompt_extend = prompt_extend
        self.watermark = watermark
        self.timeout_seconds = timeout_seconds
        self.store = store or ArtifactStore()
        self.image_synthesis = image_synthesis
        self.multimodal_synthesis = multimodal_synthesis
        self.client = client

    def _service(self) -> Any:
        if self.image_synthesis is not None:
            return self.image_synthesis
        try:
            import dashscope
            from dashscope import ImageSynthesis
        except ImportError as exc:  # pragma: no cover - deployment configuration
            raise RuntimeError("Install the dashscope package to use DashScope Image") from exc
        dashscope.base_http_api_url = self.base_url
        return ImageSynthesis

    def _uses_multimodal_api(self) -> bool:
        """qwen-image 2.x/3.x are documented through MultiModalConversation."""
        model = self.model.lower()
        return "qwen-image-3" in model or "qwen-image-2" in model

    def _multimodal_service(self) -> Any:
        if self.multimodal_synthesis is not None:
            return self.multimodal_synthesis
        try:
            import dashscope
            from dashscope import MultiModalConversation
        except ImportError as exc:  # pragma: no cover - deployment configuration
            raise RuntimeError("Install the dashscope package to use DashScope Image") from exc
        dashscope.base_http_api_url = self.base_url
        return MultiModalConversation

    def _call_multimodal(self, prompt: str) -> Any:
        return self._multimodal_service().call(
            api_key=self.api_key,
            model=self.model,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            size=self.size,
            n=1,
            prompt_extend=self.prompt_extend,
            watermark=self.watermark,
        )

    @staticmethod
    def _multimodal_image_url(response: Any) -> str | None:
        output = _field(response, "output")
        choices = _field(output, "choices") or []
        if not choices:
            return None
        message = _field(choices[0], "message")
        contents = _field(message, "content") or []
        for item in contents:
            image = _field(item, "image")
            if image:
                return str(image)
        return None

    def _download(self, url: str) -> bytes:
        # Signed storage URLs can appear in request exceptions, so keep the
        # message generic instead of echoing the upstream error.
        try:
            if self.client is None:
                response = httpx.get(url, timeout=self.timeout_seconds, follow_redirects=True)
            else:
                response = self.client.get(url, follow_redirects=True)
            if response.status_code == 429:
                raise ProviderRateLimitError(
                    model_error_message("Image", status_code=429, code="429", message=""),
                    retry_after_seconds=retry_after_seconds(response.headers),
                    status_code=429,
                    code="429",
                )
            response.raise_for_status()
        except ProviderRateLimitError:
            raise
        except httpx.HTTPError as exc:
            raise RuntimeError("首帧图片下载失败，请稍后重试。") from exc
        return response.content

    @staticmethod
    def _raise_for_api_error(response: Any) -> None:
        status_code = _field(response, "status_code")
        if status_code == 200:
            return
        code = str(_field(response, "code", "DashScopeError"))
        message = str(_field(response, "message", "unknown error"))
        if is_rate_limit(status_code=status_code, code=code, message=message):
            raise ProviderRateLimitError(
                model_error_message(
                    "Image", status_code=status_code, code=code, message=message
                ),
                retry_after_seconds=retry_after_seconds(_field(response, "headers")),
                status_code=status_code,
                code=code,
            )
        raise ProviderResponseError(
            model_error_message(
                "Image", status_code=status_code, code=code, message=message
            )
        )

    def generate(self, request: ImageRequest) -> dict:
        prompt = request.prompt[:2_000]
        if self._uses_multimodal_api():
            try:
                response = self._call_multimodal(prompt)
            except ProviderResponseError:
                raise
            except Exception as exc:
                raise sanitized_provider_error("Image", exc) from exc
            self._raise_for_api_error(response)
            url = self._multimodal_image_url(response)
            if not url:
                raise RuntimeError(
                    "DashScope Image returned no image URL in the multimodal response"
                )
        else:
            service = self._service()
            try:
                response = service.call(
                    api_key=self.api_key,
                    model=self.model,
                    prompt=prompt,
                    size=self.size,
                    n=1,
                    prompt_extend=self.prompt_extend,
                    watermark=self.watermark,
                    wait_timeout=int(self.timeout_seconds),
                )
            except ProviderResponseError:
                raise
            except Exception as exc:
                raise sanitized_provider_error("Image", exc) from exc
            self._raise_for_api_error(response)
            results = _field(_field(response, "output"), "results") or []
            url = _field(results[0], "url") if results else None
            if not url:
                raise RuntimeError("DashScope Image returned no image URL")

        image_bytes = self._download(url)
        limit = limit_for("image/png")
        if len(image_bytes) > limit:
            raise RuntimeError("Generated first frame exceeds the image size limit")
        try:
            probe = probe_asset(image_bytes, request.filename)
        except AssetValidationError as exc:
            raise RuntimeError(f"Generated first frame is not decodable: {exc}") from exc
        if not probe.mime_type.startswith("image/"):
            raise RuntimeError("Image model did not return an image payload")

        extension = ".png" if probe.mime_type == "image/png" else ".jpg"
        filename = request.filename
        if not filename.lower().endswith(extension):
            filename = f"{Path(filename).stem}{extension}"
        path = self.store.path_for(request.task_id, filename)
        temporary = self.store.path_for(request.task_id, f"{filename}.tmp")
        temporary.write_bytes(image_bytes)
        temporary.replace(path)

        digest = hashlib.sha256(image_bytes).hexdigest()
        return {
            "scene_id": request.scene_id,
            "sequence": request.sequence,
            "provider": self.provider_name,
            "model": self.model,
            "prompt": request.prompt,
            "request_id": _field(response, "request_id"),
            "path": str(path),
            "filename": path.name,
            "mime_type": probe.mime_type,
            "width": probe.width,
            "height": probe.height,
            "size_bytes": len(image_bytes),
            "content_hash": digest,
            "status": "ready",
            "error": None,
        }


def get_image_provider(settings: Settings | None = None) -> ImageProvider:
    settings = settings or get_settings()
    if settings.app_image_provider == "mock":
        raise ProviderConfigurationError(
            "APP_IMAGE_PROVIDER=mock is no longer supported; configure a real provider or "
            "leave it empty to disable the capability"
        )
    if settings.app_image_provider == "dashscope":
        api_key = (
            settings.dashscope_api_key.get_secret_value()
            if settings.dashscope_api_key
            else ""
        )
        return DashScopeImageProvider(
            api_key=api_key,
            model=settings.app_image_model,
            base_url=settings.app_dashscope_base_url,
            size=settings.app_image_size or size_for_ratio(settings.app_video_ratio),
            prompt_extend=settings.app_image_prompt_extend,
            watermark=settings.app_image_watermark,
            timeout_seconds=settings.app_image_timeout_seconds,
        )
    if not settings.app_image_provider:
        raise ProviderConfigurationError(
            "APP_IMAGE_PROVIDER is empty; the image capability is disabled"
        )
    raise ProviderConfigurationError(
        f"Unsupported APP_IMAGE_PROVIDER: {settings.app_image_provider}"
    )
