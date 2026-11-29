import base64
import hashlib
import math
import struct
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import ProviderConfigurationError, ProviderResponseError
from app.services.artifact_store import ArtifactStore
from app.services.provider_errors import model_error_message


@dataclass(frozen=True)
class SpeechRequest:
    task_id: str
    text: str
    subtitle_segments: list[str]
    target_duration_seconds: int


class SpeechProvider(Protocol):
    provider_name: str

    def synthesize(self, request: SpeechRequest) -> dict: ...


def _srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def _write_subtitles(path: Path, segments: list[str], duration: float) -> None:
    normalized = [item.strip() for item in segments if item.strip()]
    if not normalized:
        normalized = [" "]
    weights = [max(len(item), 1) for item in normalized]
    total_weight = sum(weights)
    cursor = 0.0
    blocks: list[str] = []
    for index, (text, weight) in enumerate(zip(normalized, weights, strict=True), start=1):
        end = duration if index == len(normalized) else cursor + duration * weight / total_weight
        blocks.append(
            f"{index}\n{_srt_timestamp(cursor)} --> {_srt_timestamp(end)}\n{text}\n"
        )
        cursor = end
    path.write_text("\n".join(blocks), encoding="utf-8")


MAX_AUDIO_SECONDS = 600.0


@dataclass(frozen=True)
class WavInfo:
    duration: float
    sample_rate: int
    channels: int
    sample_width: int
    frame_count: int
    repaired: bool = False


def _invalid_audio(message: str) -> ProviderResponseError:
    return ProviderResponseError(f"TTS_INVALID_AUDIO: {message}")


def _parse_wav_header(raw: bytes) -> tuple[dict, int, int] | None:
    """Return (fmt, data_offset, declared_data_size) or None if malformed."""
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return None
    position = 12
    fmt: dict | None = None
    data: tuple[int, int] | None = None
    while position + 8 <= len(raw):
        chunk_id = raw[position : position + 4]
        chunk_size = struct.unpack("<I", raw[position + 4 : position + 8])[0]
        start = position + 8
        if chunk_id == b"fmt ":
            payload = raw[start : start + chunk_size]
            if len(payload) >= 16:
                (audio_format, channels, sample_rate, byte_rate, block_align, bits) = (
                    struct.unpack("<HHIIHH", payload[:16])
                )
                fmt = {
                    "format": audio_format,
                    "channels": channels,
                    "sample_rate": sample_rate,
                    "byte_rate": byte_rate,
                    "block_align": block_align,
                    "bits": bits,
                }
        elif chunk_id == b"data":
            data = (start, chunk_size)
            break
        position = start + chunk_size + (chunk_size & 1)
    if fmt is None or data is None:
        return None
    return fmt, data[0], data[1]


def _read_frames(path: Path) -> WavInfo:
    raw = path.read_bytes()
    parsed = _parse_wav_header(raw)
    if parsed is None:
        raise _invalid_audio("文件不是有效的 RIFF/WAV 或缺少 fmt/data 块")
    fmt, data_offset, declared_size = parsed
    channels = int(fmt["channels"])
    sample_rate = int(fmt["sample_rate"])
    bits = int(fmt["bits"])
    if channels <= 0 or sample_rate <= 0 or bits <= 0 or bits % 8:
        raise _invalid_audio("WAV 采样率、声道或位深无效")
    frame_size = channels * (bits // 8)
    actual_size = max(0, min(declared_size, len(raw) - data_offset))
    if actual_size <= 0:
        raise _invalid_audio("WAV 数据块为空")
    if actual_size < declared_size:
        # The original DashScope file declared ~44,739s of frames while the
        # file body only held ~104s. Repair only when the bytes that do exist
        # form complete PCM frames; otherwise reject instead of guessing.
        if int(fmt["format"]) != 1:
            raise _invalid_audio("WAV 数据块被截断且不是 PCM，无法安全修复")
        if actual_size % frame_size:
            raise _invalid_audio("WAV 数据块被截断且样本不完整")
        repaired = path.with_name(f"{path.name}.repaired.wav")
        try:
            with wave.open(str(repaired), "wb") as audio:
                audio.setnchannels(channels)
                audio.setsampwidth(bits // 8)
                audio.setframerate(sample_rate)
                audio.writeframes(raw[data_offset : data_offset + actual_size])
            repaired.replace(path)
        except (OSError, wave.Error) as exc:
            repaired.unlink(missing_ok=True)
            raise _invalid_audio("WAV 头部与实际样本不一致，重新封装失败") from exc
        repaired_info = _read_frames(path)
        return WavInfo(
            duration=repaired_info.duration,
            sample_rate=repaired_info.sample_rate,
            channels=repaired_info.channels,
            sample_width=repaired_info.sample_width,
            frame_count=repaired_info.frame_count,
            repaired=True,
        )
    if declared_size % frame_size:
        raise _invalid_audio("WAV 数据块长度不是完整样本帧的整数倍")
    declared_frames = declared_size // frame_size
    try:
        with wave.open(str(path), "rb") as audio:
            header_frames = audio.getnframes()
            header_rate = audio.getframerate()
    except (EOFError, wave.Error) as exc:
        raise _invalid_audio("WAV 文件无法解码") from exc
    if header_rate <= 0 or header_frames <= 0:
        raise _invalid_audio("WAV 没有可解码的音频帧")
    if header_frames > declared_frames:
        raise _invalid_audio("WAV 头部声明的帧数超过实际数据")
    duration = header_frames / header_rate
    if not math.isfinite(duration) or duration <= 0:
        raise _invalid_audio("WAV 时长无效")
    return WavInfo(
        duration=duration,
        sample_rate=header_rate,
        channels=channels,
        sample_width=bits // 8,
        frame_count=header_frames,
    )


def _validate_audio_duration(info: WavInfo, target_seconds: int) -> None:
    if not math.isfinite(info.duration) or info.duration <= 0:
        raise _invalid_audio("配音时长为空或不是有限正数")
    if info.duration > MAX_AUDIO_SECONDS:
        raise _invalid_audio(
            f"配音时长 {info.duration:.1f}s 超过 {MAX_AUDIO_SECONDS:.0f}s 上限"
        )
    if target_seconds and target_seconds > 0:
        limit = target_seconds
        if info.duration > limit:
            raise _invalid_audio(
                f"配音时长 {info.duration:.1f}s 明显超出目标 {target_seconds}s"
                f"（允许上限 {limit:.1f}s），请修改文案或重新合成"
            )


def _wav_info(path: Path, target_seconds: int) -> WavInfo:
    info = _read_frames(path)
    _validate_audio_duration(info, target_seconds)
    return info


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


class CosyVoiceSpeechProvider:
    """Adapter for CosyVoice's FastAPI SFT endpoint.

    The upstream endpoint returns headerless signed 16-bit PCM, so this adapter
    wraps the response in a WAV container before handing it to the Video Agent.
    """

    provider_name = "cosyvoice"

    def __init__(
        self,
        *,
        base_url: str,
        voice: str,
        sample_rate: int,
        api_key: str | None = None,
        timeout_seconds: float = 180.0,
        store: ArtifactStore | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.voice = voice
        self.sample_rate = sample_rate
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.store = store or ArtifactStore()
        self.client = client

    def synthesize(self, request: SpeechRequest) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        payload = {"tts_text": request.text, "spk_id": self.voice}
        if self.client is None:
            response = httpx.post(
                f"{self.base_url}/inference_sft",
                data=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        else:
            response = self.client.post(
                f"{self.base_url}/inference_sft", data=payload, headers=headers
            )
        response.raise_for_status()
        if not response.content:
            raise RuntimeError("CosyVoice returned an empty audio response")

        audio_path = self.store.path_for(request.task_id, "narration.wav")
        temporary_path = self.store.path_for(request.task_id, "narration.tmp.wav")
        subtitle_path = self.store.path_for(request.task_id, "subtitles.srt")
        with wave.open(str(temporary_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(self.sample_rate)
            audio.writeframes(response.content)
        try:
            info = _wav_info(temporary_path, request.target_duration_seconds)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
        temporary_path.replace(audio_path)
        _write_subtitles(subtitle_path, request.subtitle_segments, info.duration)
        return {
            "provider": self.provider_name,
            "path": str(audio_path),
            "filename": audio_path.name,
            "mime_type": "audio/wav",
            "duration_seconds": info.duration,
            "sample_rate": info.sample_rate,
            "size_bytes": audio_path.stat().st_size,
            "subtitle_path": str(subtitle_path),
            "subtitle_filename": subtitle_path.name,
        }


class DashScopeSpeechProvider:
    provider_name = "dashscope"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        voice: str,
        language: str,
        base_url: str,
        timeout_seconds: float = 180.0,
        store: ArtifactStore | None = None,
        synthesizer: Callable[..., Any] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        if not model or not model.strip():
            raise ProviderConfigurationError("APP_TTS_MODEL must name a real TTS model")
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is required for DashScope TTS")
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.language = language
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.store = store or ArtifactStore()
        self.synthesizer = synthesizer
        self.client = client

    def _call(self, text: str) -> Any:
        synthesizer = self.synthesizer
        if synthesizer is None:
            try:
                import dashscope
            except ImportError as exc:  # pragma: no cover - deployment configuration
                raise RuntimeError("Install the dashscope package to use DashScope TTS") from exc
            dashscope.base_http_api_url = self.base_url
            synthesizer = dashscope.audio.qwen_tts.SpeechSynthesizer.call
        return synthesizer(
            model=self.model,
            api_key=self.api_key,
            text=text,
            voice=self.voice,
            language_type=self.language,
        )

    def _preserve_original(self, task_id: str, wav_bytes: bytes) -> None:
        """Keep the raw provider payload for diagnosis without exposing it."""
        digest = hashlib.sha256(wav_bytes).hexdigest()[:8]
        path = self.store.path_for(task_id, f"narration.original-{digest}.wav")
        if not path.is_file():
            path.write_bytes(wav_bytes)

    def _download_audio(self, url: str) -> bytes:
        if self.client is None:
            response = httpx.get(
                url, timeout=self.timeout_seconds, follow_redirects=True
            )
        else:
            response = self.client.get(url, follow_redirects=True)
        response.raise_for_status()
        return response.content

    def synthesize(self, request: SpeechRequest) -> dict:
        response = self._call(request.text)
        status_code = _field(response, "status_code")
        if status_code != 200:
            code = _field(response, "code", "DashScopeError")
            message = _field(response, "message", "unknown error")
            raise ProviderResponseError(
                model_error_message(
                    "TTS", status_code=status_code, code=str(code), message=str(message)
                )
            )
        output = _field(response, "output")
        audio = _field(output, "audio")
        audio_url = _field(audio, "url")
        audio_data = _field(audio, "data")
        if audio_url:
            wav_bytes = self._download_audio(audio_url)
        elif audio_data:
            wav_bytes = base64.b64decode(audio_data)
        else:
            raise RuntimeError("DashScope TTS returned no audio URL or data")

        audio_path = self.store.path_for(request.task_id, "narration.wav")
        temporary_path = self.store.path_for(request.task_id, "narration.tmp.wav")
        subtitle_path = self.store.path_for(request.task_id, "subtitles.srt")
        temporary_path.write_bytes(wav_bytes)
        try:
            info = _wav_info(temporary_path, request.target_duration_seconds)
        except Exception:
            self._preserve_original(request.task_id, wav_bytes)
            temporary_path.unlink(missing_ok=True)
            raise
        if info.repaired:
            self._preserve_original(request.task_id, wav_bytes)
        temporary_path.replace(audio_path)
        _write_subtitles(subtitle_path, request.subtitle_segments, info.duration)
        return {
            "provider": self.provider_name,
            "model": self.model,
            "voice": self.voice,
            "request_id": _field(response, "request_id"),
            "path": str(audio_path),
            "filename": audio_path.name,
            "mime_type": "audio/wav",
            "duration_seconds": info.duration,
            "sample_rate": info.sample_rate,
            "size_bytes": audio_path.stat().st_size,
            "subtitle_path": str(subtitle_path),
            "subtitle_filename": subtitle_path.name,
            "audio_repaired": info.repaired,
        }


def get_speech_provider(settings: Settings | None = None) -> SpeechProvider:
    settings = settings or get_settings()
    if settings.app_tts_provider == "mock":
        raise ProviderConfigurationError(
            "APP_TTS_PROVIDER=mock is no longer supported; configure a real provider or "
            "leave it empty to disable the capability"
        )
    if settings.app_tts_provider == "dashscope":
        api_key = (
            settings.dashscope_api_key.get_secret_value()
            if settings.dashscope_api_key
            else ""
        )
        return DashScopeSpeechProvider(
            api_key=api_key,
            model=settings.app_tts_model,
            voice=settings.app_tts_voice,
            language=settings.app_tts_language,
            base_url=settings.app_dashscope_base_url,
            timeout_seconds=settings.app_tts_timeout_seconds,
        )
    if settings.app_tts_provider == "cosyvoice":
        api_key = (
            settings.app_tts_api_key.get_secret_value() if settings.app_tts_api_key else None
        )
        return CosyVoiceSpeechProvider(
            base_url=settings.app_tts_base_url,
            voice=settings.app_tts_voice,
            sample_rate=settings.app_tts_sample_rate,
            api_key=api_key,
            timeout_seconds=settings.app_tts_timeout_seconds,
        )
    if not settings.app_tts_provider:
        raise ProviderConfigurationError(
            "APP_TTS_PROVIDER is empty; the TTS capability is disabled"
        )
    raise ProviderConfigurationError(
        f"Unsupported APP_TTS_PROVIDER: {settings.app_tts_provider}"
    )
