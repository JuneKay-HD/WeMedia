import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.services.image import ImageRequest, get_image_provider
from app.services.media_postprocess import (
    DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS,
    FFmpegAssembler,
    MediaPostprocessError,
    ensure_media_tools,
    probe_media_with,
    resolve_ffprobe,
    validate_clip,
)
from app.services.provider_errors import model_error_message, sanitized_provider_error

MAX_SHOTS = 60
MAX_NARRATION_SECONDS = 600.0
IMAGE_PROMPT_LIMIT = 1_500
MOTION_PROMPT_LIMIT = 800
MANIFEST_NAME = "shots.manifest.json"
RATE_LIMIT_MAX_RETRIES = 3
RATE_LIMIT_MAX_CONSECUTIVE = 3
RATE_LIMIT_BASE_SECONDS = 2.0
RATE_LIMIT_MAX_SECONDS = 30.0

_STYLE_SUFFIX = "电影感写实画面，自然光，细节清晰，画面内不出现文字、字幕或水印。"
_MOTION_SUFFIX = (
    "镜头运动自然连贯，保持首帧中人物外貌、服装、场景布局和色彩不变，不出现文字。"
)


def _safe_upload_failure(exc: Exception) -> str:
    """Classify OSS failures without exposing signed URLs or credentials."""
    details = str(exc).lower()
    if any(marker in details for marker in ("429", "throttl", "rate limit", "too many requests")):
        return "首帧图片上传被限流，请稍后重试。"
    if any(
        marker in details
        for marker in ("403", "accessdenied", "forbidden", "permission denied")
    ):
        return "首帧图片上传被拒绝（403/AccessDenied），请检查 DashScope 文件上传权限。"
    if any(marker in details for marker in ("401", "unauthorized", "invalidapikey")):
        return "首帧图片上传鉴权失败，请检查 DashScope API Key。"
    if any(
        marker in details
        for marker in ("timeout", "timed out", "connection", "ssl", "certificate")
    ):
        return "首帧图片上传网络连接或超时失败，请检查到 DashScope/OSS 的网络。"
    status = re.search(r"(?:http\s*|status\s*[:=]?\s*)(5\d\d)\b", details)
    if status:
        return f"首帧图片上传服务端错误（HTTP {status.group(1)}），请稍后重试。"
    return "首帧图片上传失败，请检查 DashScope 文件上传权限和网络后重试。"


@dataclass(frozen=True)
class VideoRequest:
    task_id: str
    content: dict
    audio_asset: dict


class VideoProvider(Protocol):
    provider_name: str

    def render(self, request: VideoRequest) -> dict: ...


def supports_staged_render(provider: object) -> bool:
    """True when the provider can stop at first-frame and silent-picture gates."""
    return all(
        callable(getattr(provider, name, None))
        for name in ("render_first_frames", "render_video", "mux_final")
    )


@dataclass(frozen=True)
class Shot:
    """One image-to-video unit derived from one or more storyboard scenes.

    ``duration`` is the integer clip length sent to the model; ``slot_seconds``
    is this shot's exact share of the narration timeline and is what FFmpeg
    trims or freezes each segment to during concatenation.
    """

    scene_id: str
    sequence: int
    source_sequences: tuple[int, ...]
    narration: str
    subtitle: str
    image_prompt: str
    motion_prompt: str
    duration: int
    slot_seconds: float

    @property
    def image_filename(self) -> str:
        return f"{self.scene_id}.first-frame.png"

    @property
    def clip_filename(self) -> str:
        return f"{self.scene_id}.clip.mp4"


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _scene_id(index: int) -> str:
    return f"scene-{index:03d}"


def ordered_scenes(content: dict) -> list[dict]:
    """Sort by ``sequence`` and reject duplicates, gaps or empty entries."""
    scenes = [scene for scene in content.get("scenes") or [] if isinstance(scene, dict)]
    if not scenes:
        raise ProviderResponseError("short_video content has no storyboard scenes")
    for index, scene in enumerate(scenes, start=1):
        if not str(scene.get("narration") or "").strip():
            raise ProviderResponseError(f"storyboard scene #{index} has empty narration")
        if not str(scene.get("visual_prompt") or "").strip():
            raise ProviderResponseError(f"storyboard scene #{index} has empty visual_prompt")
    try:
        sequences = [int(scene.get("sequence")) for scene in scenes]
    except (TypeError, ValueError) as exc:
        raise ProviderResponseError("storyboard scene sequence must be an integer") from exc
    if len(set(sequences)) != len(sequences):
        raise ProviderResponseError("storyboard scene sequence values must be unique")
    if sorted(sequences) != list(range(1, len(scenes) + 1)):
        raise ProviderResponseError(
            f"storyboard scene sequence must be contiguous from 1; got {sorted(sequences)}"
        )
    if len(scenes) > MAX_SHOTS:
        raise ProviderResponseError(
            f"storyboard has {len(scenes)} shots; at most {MAX_SHOTS} supported"
        )
    return [scene for _, scene in sorted(zip(sequences, scenes, strict=True), key=lambda p: p[0])]


def _image_prompt(content: dict, scene: dict) -> str:
    subject = str(scene.get("first_frame_prompt") or scene.get("visual_prompt") or "").strip()
    title = str(content.get("title") or "").strip()
    parts = [f"首帧画面：{subject}"]
    if title:
        parts.append(f"视频主题：{title}")
    parts.append(_STYLE_SUFFIX)
    return "。".join(part for part in parts if part)[:IMAGE_PROMPT_LIMIT]


def _motion_prompt(scene: dict) -> str:
    movement = str(scene.get("motion_prompt") or "").strip()
    visual = str(scene.get("visual_prompt") or "").strip()
    base = movement or f"以首帧为起点，{visual}在画面中自然发生细微动态"
    return f"{base}。{_MOTION_SUFFIX}"[:MOTION_PROMPT_LIMIT]


def allocate_shots(
    content: dict,
    narration_duration: float,
    *,
    min_seconds: int,
    max_seconds: int,
) -> list[Shot]:
    """Split the narration timeline into model-valid per-shot clip units.

    Rules:
    - durations follow each scene's narration character count, which is the
      same weighting the SRT generator uses, so subtitle boundaries and shot
      boundaries share one timeline;
    - a scene shorter than the model minimum merges into the neighbouring
      shot instead of being dropped;
    - a scene longer than the model maximum splits into several clips that all
      reuse that scene's first frame, so the visual track still covers the
      whole narration (no end-of-video freeze masking a gap).
    """
    if narration_duration <= 0:
        raise ProviderResponseError("narration duration must be positive to plan shots")
    if min_seconds < 1 or max_seconds < min_seconds:
        raise ProviderResponseError("invalid per-shot duration bounds")
    scenes = ordered_scenes(content)
    weights = [max(len(str(scene.get("narration") or "").strip()), 1) for scene in scenes]
    total_weight = sum(weights)
    exact = [narration_duration * weight / total_weight for weight in weights]

    groups: list[list[dict]] = [[scene] for scene in scenes]
    exact_groups: list[float] = list(exact)
    # Merge undersized shots into the previous shot; the first one flows into
    # the next. Each original scene appears in exactly one group.
    index = 0
    while len(groups) > 1 and index < len(groups):
        if exact_groups[index] >= min_seconds:
            index += 1
            continue
        if index == 0:
            groups[1] = groups[0] + groups[1]
            exact_groups[1] += exact_groups[0]
            del groups[0], exact_groups[0]
        else:
            groups[index - 1].extend(groups[index])
            exact_groups[index - 1] += exact_groups[index]
            del groups[index], exact_groups[index]
            index = max(0, index - 1)

    # Split oversized shots into evenly sized pieces (same frame, same prompt).
    split_groups: list[list[dict]] = []
    split_durations: list[float] = []
    for group, length in zip(groups, exact_groups, strict=True):
        pieces = max(1, int(length // max_seconds) + (1 if length % max_seconds else 0))
        if pieces == 1:
            split_groups.append(group)
            split_durations.append(length)
            continue
        # int() previously, keep float division for an exact sum.
        piece_length = length / pieces
        for _ in range(pieces):
            split_groups.append(list(group))
            split_durations.append(piece_length)

    # Integer generation durations closest to each slot, clamped to the model
    # bounds, and adjusted so the clip total covers the narration.
    generation = [
        min(max(int(round(length)), min_seconds), max_seconds)
        for length in split_durations
    ]
    target_total = max(
        min(round(narration_duration), len(generation) * max_seconds),
        len(generation) * min_seconds,
    )
    fractional = [length - int(length) for length in split_durations]
    while sum(generation) < target_total:
        candidates = [
            index
            for index, value in enumerate(generation)
            if value < max_seconds
        ]
        if not candidates:
            break
        # Give the extra second to the shot with the largest decimal remainder.
        index = max(candidates, key=lambda i: (fractional[i], split_durations[i]))
        generation[index] += 1
        fractional[index] = 0.0
    while sum(generation) > target_total:
        candidates = [
            index
            for index, value in enumerate(generation)
            if value > min_seconds
        ]
        if not candidates:
            break
        index = min(candidates, key=lambda i: (fractional[i], split_durations[i]))
        generation[index] -= 1
        fractional[index] = 0.0

    shots: list[Shot] = []
    for index, (group, length, duration) in enumerate(
        zip(split_groups, split_durations, generation, strict=True), start=1
    ):
        first = group[0]
        shots.append(
            Shot(
                scene_id=_scene_id(index),
                sequence=index,
                source_sequences=tuple(int(scene["sequence"]) for scene in group),
                narration="".join(str(scene.get("narration") or "") for scene in group),
                subtitle="".join(
                    str(scene.get("subtitle") or scene.get("narration") or "")
                    for scene in group
                ),
                image_prompt=_image_prompt(content, first),
                motion_prompt=_motion_prompt(first),
                duration=duration,
                slot_seconds=round(length, 3),
            )
        )
    # Absorb float rounding in the last slot so the timeline is exact.
    if shots:
        drift = narration_duration - sum(shot.slot_seconds for shot in shots)
        last = shots[-1]
        shots[-1] = Shot(
            scene_id=last.scene_id,
            sequence=last.sequence,
            source_sequences=last.source_sequences,
            narration=last.narration,
            subtitle=last.subtitle,
            image_prompt=last.image_prompt,
            motion_prompt=last.motion_prompt,
            duration=last.duration,
            slot_seconds=round(last.slot_seconds + drift, 3),
        )
    # MAX_SHOTS must apply to the plan after undersized scenes merge and
    # oversized scenes split; checking only the raw scene count let a corrupt
    # audio duration expand 8 scenes into thousands of paid image calls.
    if len(shots) > MAX_SHOTS:
        raise ProviderResponseError(
            f"旁白时长 {narration_duration:.1f}s、原始分镜 {len(scenes)} 个，"
            f"拆分后计划 {len(shots)} 个镜头，超过上限 {MAX_SHOTS}；"
            "未提交任何图片任务"
        )
    return shots


def _hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _image_plan_hash(shot: Shot, signature: dict) -> str:
    return _hash({"image_prompt": shot.image_prompt, **signature})


def _clip_plan_hash(shot: Shot, signature: dict) -> str:
    return _hash(
        {
            "motion_prompt": shot.motion_prompt,
            "duration": shot.duration,
            "slot_seconds": shot.slot_seconds,
            **signature,
        }
    )


def _write_manifest(
    path: Path,
    shots: list[dict],
    source_duration: float,
    narration_duration: float,
) -> None:
    payload = {
        "version": 1,
        "source_duration_seconds": round(source_duration, 3),
        "narration_duration_seconds": round(narration_duration, 3),
        "shots": shots,
    }
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)


class RateLimitStopped(Exception):
    """The shared guard stopped further paid submissions for this stage."""


class RateLimitGuard:
    """Bounded exponential backoff shared by concurrent per-shot workers.

    After ``max_consecutive`` throttles the guard stops the remaining shots
    instead of letting every worker retry a paid image call immediately.
    """

    def __init__(
        self,
        *,
        max_retries: int = RATE_LIMIT_MAX_RETRIES,
        max_consecutive: int = RATE_LIMIT_MAX_CONSECUTIVE,
        base_seconds: float = RATE_LIMIT_BASE_SECONDS,
        max_seconds: float = RATE_LIMIT_MAX_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_retries = max(0, max_retries)
        self.max_consecutive = max(1, max_consecutive)
        self.base_seconds = base_seconds
        self.max_seconds = max_seconds
        self._sleep = sleep
        self._jitter = jitter
        self._clock = clock
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._consecutive = 0
        self.stopped = False
        self.last_delay: float | None = None

    def before_request(self) -> None:
        while True:
            with self._lock:
                if self.stopped:
                    raise RateLimitStopped()
                wait = max(0.0, self._cooldown_until - self._clock())
            if wait <= 0:
                return
            self._sleep(min(wait, self.max_seconds))

    def on_success(self) -> None:
        with self._lock:
            self._consecutive = 0

    def on_rate_limit(self, retry_after_seconds: float | None) -> float:
        with self._lock:
            self._consecutive += 1
            delay = (
                retry_after_seconds
                if retry_after_seconds is not None
                else min(
                    self.max_seconds,
                    self.base_seconds * (2 ** (self._consecutive - 1)),
                )
            )
            delay = min(max(0.0, delay), self.max_seconds)
            delay += self._jitter() * min(1.0, delay * 0.25)
            self._cooldown_until = max(self._cooldown_until, self._clock() + delay)
            self.last_delay = delay
            if self._consecutive >= self.max_consecutive:
                self.stopped = True
            return delay

    @property
    def next_retry_at(self) -> str | None:
        with self._lock:
            if self.last_delay is None:
                return None
            return (datetime.now(UTC) + timedelta(seconds=self.last_delay)).isoformat()


class ShotRenderError(ProviderResponseError):
    """A required shot failed; completed shot assets remain on disk.

    ``state_update`` lets the runner persist the per-shot plan and statuses even
    though the run fails, so the task detail can show and retry failed shots.
    """

    def __init__(
        self,
        message: str,
        *,
        shots: list[dict] | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.state_update = {"shots": shots} if shots is not None else None
        self.retry_after_seconds = retry_after_seconds


class DashScopeVideoProvider:
    """Storyboard pipeline: per-shot first frame, per-shot I2V, concat, mux.

    Each shot is an independent paid unit. Failures retry only the affected
    shot; the manifest's plan hashes decide which paid assets can be reused on
    the next attempt.
    """

    provider_name = "dashscope"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        resolution: str,
        ratio: str,
        duration_seconds: int,
        prompt_extend: bool,
        watermark: bool,
        timeout_seconds: float = 600.0,
        min_duration_seconds: int = 2,
        max_duration_seconds: int = 30,
        image_max_attempts: int = 2,
        video_max_attempts: int = 2,
        image_concurrency: int = 2,
        video_concurrency: int = 2,
        rate_limit_max_retries: int = RATE_LIMIT_MAX_RETRIES,
        rate_limit_max_consecutive: int = RATE_LIMIT_MAX_CONSECUTIVE,
        rate_limit_base_seconds: float = RATE_LIMIT_BASE_SECONDS,
        rate_limit_max_seconds: float = RATE_LIMIT_MAX_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
        first_frame_uploader: Callable[[Path], str] | None = None,
        store: ArtifactStore | None = None,
        video_synthesis: Any | None = None,
        image_provider: Any | None = None,
        client: httpx.Client | None = None,
        assembler: Any | None = None,
        clip_validator: Any | None = None,
        settings: Settings | None = None,
    ) -> None:
        if not model or not model.strip():
            raise ProviderConfigurationError("APP_VIDEO_MODEL must name a real video model")
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is required for DashScope Video")
        if min_duration_seconds < 1 or max_duration_seconds < min_duration_seconds:
            raise ProviderConfigurationError(
                "APP_VIDEO_MIN/MAX_DURATION_SECONDS are inconsistent"
            )
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.resolution = resolution
        self.ratio = ratio
        self.duration_seconds = duration_seconds
        self.min_duration_seconds = min_duration_seconds
        self.max_duration_seconds = max_duration_seconds
        self.image_max_attempts = max(1, image_max_attempts)
        self.video_max_attempts = max(1, video_max_attempts)
        self.image_concurrency = max(1, image_concurrency)
        self.video_concurrency = max(1, video_concurrency)
        self.rate_limit_max_retries = max(0, rate_limit_max_retries)
        self.rate_limit_max_consecutive = max(1, rate_limit_max_consecutive)
        self.rate_limit_base_seconds = rate_limit_base_seconds
        self.rate_limit_max_seconds = rate_limit_max_seconds
        self.sleep = sleep
        self.jitter = jitter
        self.first_frame_uploader = first_frame_uploader
        self._frame_url_cache: dict[str, str] = {}
        self._frame_url_lock = threading.Lock()
        self.prompt_extend = prompt_extend
        self.watermark = watermark
        self.timeout_seconds = timeout_seconds
        self.store = store or ArtifactStore()
        self.video_synthesis = video_synthesis
        self.image_provider = image_provider
        self.client = client
        self.assembler = assembler
        self.clip_validator = clip_validator
        self.settings = settings or get_settings()

    # -- provider plumbing -------------------------------------------------
    def _service(self) -> Any:
        if self.video_synthesis is not None:
            return self.video_synthesis
        try:
            import dashscope
            from dashscope import VideoSynthesis
        except ImportError as exc:  # pragma: no cover - deployment configuration
            raise RuntimeError("Install the dashscope package to use DashScope Video") from exc
        dashscope.base_http_api_url = self.base_url
        return VideoSynthesis

    def _images(self) -> Any:
        if self.image_provider is None:
            self.image_provider = get_image_provider(self.settings)
        return self.image_provider

    def _download(self, url: str) -> bytes:
        # The result URL may be a signed object-storage link; never surface
        # request errors verbatim because they can contain that signature.
        try:
            if self.client is None:
                response = httpx.get(url, timeout=self.timeout_seconds, follow_redirects=True)
            else:
                response = self.client.get(url, follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError("生成的视频片段下载失败，请稍后重试。") from exc
        return response.content

    @staticmethod
    def _raise_for_api_error(response: Any) -> None:
        if _field(response, "status_code") == 200:
            return
        raise ProviderResponseError(
            model_error_message(
                "Video",
                status_code=_field(response, "status_code"),
                code=str(_field(response, "code", "DashScopeError")),
                message=str(_field(response, "message", "unknown error")),
            )
        )

    def _assembler(self) -> Any:
        if self.assembler is None:
            self.assembler = FFmpegAssembler(settings=self.settings)
        return self.assembler

    def _ensure_media_tools(self) -> None:
        """Fail before paid downloads when ffmpeg/ffprobe are missing."""
        if self.clip_validator is None or self.assembler is None:
            try:
                ensure_media_tools(
                    self.settings.app_ffmpeg_binary,
                    getattr(self.settings, "app_ffprobe_binary", ""),
                )
            except MediaPostprocessError as exc:
                raise ProviderConfigurationError(str(exc)) from exc

    def _validate_clip(self, path: Path, *, timeout: float) -> Any:
        if self.clip_validator is not None:
            return self.clip_validator(path, timeout=timeout)
        ffprobe = resolve_ffprobe(
            getattr(self.settings, "app_ffprobe_binary", ""),
            self.settings.app_ffmpeg_binary,
        )
        return validate_clip(
            path,
            timeout=timeout,
            prober=lambda media_path, timeout=120.0: probe_media_with(
                ffprobe, media_path, timeout
            ),
        )

    @staticmethod
    def _local_image_url(path: Path) -> str:
        """A ``file://`` URI consumed by DashScope's upload helper."""
        return path.resolve().as_uri()

    def _first_frame_url(self, image: dict) -> str:
        """Return a DashScope-reachable URL for a local first frame.

        ``VideoSynthesis.async_call`` does not upload local files; passing a
        ``file://`` URL makes task creation fail with ``url error``. Upload the
        frame through DashScope's OSS helper first and never echo the signed
        URL in errors.
        """
        path = Path(image["path"])
        if self.first_frame_uploader is not None:
            return self.first_frame_uploader(path)
        cache_key = str(image.get("content_hash") or "")
        if not cache_key:
            cache_key = hashlib.sha256(path.read_bytes()).hexdigest()
        with self._frame_url_lock:
            cached = self._frame_url_cache.get(cache_key)
        if cached:
            return cached
        try:
            from dashscope.utils.oss_utils import upload_file
        except ImportError as exc:  # pragma: no cover - deployment configuration
            raise ProviderConfigurationError(
                "Install the dashscope package to upload first frames"
            ) from exc
        try:
            url = upload_file(
                model=self.model,
                upload_path=self._local_image_url(path),
                api_key=self.api_key,
            )
        except Exception as exc:
            message = _safe_upload_failure(exc)
            if "被限流" in message:
                raise ProviderRateLimitError(
                    message,
                    status_code=429,
                    code="UploadThrottled",
                ) from exc
            raise ProviderResponseError(message) from exc
        if not url:
            raise ProviderResponseError("首帧图片上传未返回可用 URL，请稍后重试。")
        with self._frame_url_lock:
            self._frame_url_cache[cache_key] = url
        return url

    def _archive_existing(self, task_id: str, path: Path) -> None:
        """Keep the previous bytes before replacing a reviewed artifact.

        The current manifest always points at the newest asset, while earlier
        versions remain in ``history/`` so an overwrite never erases evidence
        that a human approved.
        """
        if not path.is_file():
            return
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        digest_hex = digest.hexdigest()
        archive_dir = self.store.task_directory(task_id) / "history"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archived = archive_dir / f"{path.stem}.{digest_hex[:12]}{path.suffix}"
        if not archived.exists():
            shutil.copy2(path, archived)

    # -- per-shot steps ----------------------------------------------------
    def _image_signature(self) -> dict:
        return {
            "model": str(getattr(self.image_provider, "model", "") or ""),
            "size": str(getattr(self.image_provider, "size", "") or ""),
            "ratio": self.ratio,
        }

    def _ensure_first_frame(
        self,
        request: VideoRequest,
        shot: Shot,
        previous: dict,
        *,
        guard: RateLimitGuard | None = None,
        force: bool = False,
    ) -> dict:
        plan_hash = _image_plan_hash(shot, self._image_signature())
        image = previous.get("image") or {}
        if (
            not force
            and image.get("plan_hash") == plan_hash
            and image.get("status") == "ready"
            and image.get("path")
            and Path(image["path"]).is_file()
        ):
            return {**image, "reused": True}

        guard = guard or RateLimitGuard(
            max_retries=self.rate_limit_max_retries,
            max_consecutive=self.rate_limit_max_consecutive,
            base_seconds=self.rate_limit_base_seconds,
            max_seconds=self.rate_limit_max_seconds,
            sleep=self.sleep,
            jitter=self.jitter,
        )
        path = self.store.path_for(request.task_id, shot.image_filename)
        self._archive_existing(request.task_id, path)
        last_error: Exception | None = None
        error_code: str | None = None
        retry_after: float | None = None
        generation_attempts = 0
        rate_limit_attempts = 0
        started = time.monotonic()
        while generation_attempts < self.image_max_attempts:
            try:
                guard.before_request()
            except RateLimitStopped:
                last_error = RuntimeError("图片服务持续限流，已暂停剩余镜头")
                error_code = "RATE_LIMIT"
                break
            try:
                # A stale frame must not survive a failed retry and be mistaken
                # for this plan's asset.
                path.unlink(missing_ok=True)
                record = self._images().generate(
                    ImageRequest(
                        task_id=request.task_id,
                        filename=shot.image_filename,
                        prompt=shot.image_prompt,
                        scene_id=shot.scene_id,
                        sequence=shot.sequence,
                    )
                )
                guard.on_success()
                record.update(
                    plan_hash=plan_hash,
                    attempts=generation_attempts + rate_limit_attempts + 1,
                    elapsed_seconds=round(time.monotonic() - started, 2),
                    reused=False,
                )
                return record
            except ProviderRateLimitError as exc:
                # Honour Retry-After when present; otherwise the shared guard
                # applies exponential backoff and eventually stops new work.
                last_error = exc
                error_code = "RATE_LIMIT"
                rate_limit_attempts += 1
                delay = guard.on_rate_limit(exc.retry_after_seconds)
                retry_after = delay if retry_after is None else min(retry_after, delay)
                if (
                    rate_limit_attempts > self.rate_limit_max_retries
                    or guard.stopped
                ):
                    break
            except Exception as exc:  # retried per shot, never globally
                last_error = exc
                error_code = "GENERATION"
                generation_attempts += 1
        error = str(last_error) if last_error is not None else "首帧生成失败"
        record = {
            "scene_id": shot.scene_id,
            "prompt": shot.image_prompt,
            "plan_hash": plan_hash,
            "status": "failed",
            "error": error,
            "error_code": error_code or "GENERATION",
            "attempts": generation_attempts + rate_limit_attempts,
            "elapsed_seconds": round(time.monotonic() - started, 2),
        }
        if retry_after is not None:
            record["retry_after_seconds"] = round(retry_after, 2)
            record["next_retry_at"] = (
                datetime.now(UTC) + timedelta(seconds=retry_after)
            ).isoformat()
        return record

    def _submit_clip(self, shot: Shot, image: dict) -> Any:
        service = self._service()
        try:
            return service.async_call(
                api_key=self.api_key,
                model=self.model,
                prompt=shot.motion_prompt,
                media=[
                    {
                        "type": "first_frame",
                        "url": self._first_frame_url(image),
                    }
                ],
                resolution=self.resolution,
                ratio=self.ratio,
                duration=shot.duration,
                prompt_extend=self.prompt_extend,
                audio=False,
                watermark=self.watermark,
            )
        except ProviderResponseError:
            raise
        except Exception as exc:
            raise sanitized_provider_error("Video", exc) from exc

    def _await_clip(self, service: Any, task: Any) -> dict:
        try:
            result = service.wait(
                task=task, api_key=self.api_key, wait_timeout=int(self.timeout_seconds)
            )
        except Exception as exc:
            raise sanitized_provider_error("Video", exc) from exc
        self._raise_for_api_error(result)
        output = _field(result, "output")
        video_url = _field(output, "video_url")
        if not video_url:
            raise RuntimeError("DashScope Video returned no video URL")
        video_bytes = self._download(video_url)
        if not video_bytes or b"ftyp" not in video_bytes[:64]:
            raise RuntimeError("DashScope Video response is not a valid MP4 file")
        return {
            "video_bytes": video_bytes,
            "request_id": _field(result, "request_id"),
            "remote_task_id": _field(output, "task_id")
            or _field(_field(task, "output"), "task_id"),
        }

    def _clip_signature(self) -> dict:
        return {
            "model": self.model,
            "resolution": self.resolution,
            "ratio": self.ratio,
            "prompt_extend": self.prompt_extend,
        }

    def _ensure_clip(
        self,
        request: VideoRequest,
        shot: Shot,
        previous: dict,
        *,
        force: bool = False,
    ) -> dict:
        plan_hash = _clip_plan_hash(shot, self._clip_signature())
        image = previous.get("image") or {}
        image_hash = image.get("content_hash")
        clip = previous.get("clip") or {}
        target = self.store.path_for(request.task_id, shot.clip_filename)
        if (
            not force
            and clip.get("plan_hash") == plan_hash
            and clip.get("image_content_hash") == image_hash
            and clip.get("status") == "ready"
            and target.is_file()
        ):
            return {**clip, "reused": True}

        service = self._service()
        # Resume the old remote task only when it was produced for this exact
        # plan and first frame; otherwise it would return stale footage.
        remote_task_id = (
            clip.get("remote_task_id")
            if not force
            and clip.get("plan_hash") == plan_hash
            and clip.get("image_content_hash") == image_hash
            else None
        )
        last_error: Exception | None = None
        started = time.monotonic()
        for attempt in range(1, self.video_max_attempts + 1):
            try:
                resumed = bool(remote_task_id)
                if resumed:
                    # Resume a submitted remote task rather than paying again.
                    task = remote_task_id
                else:
                    task = self._submit_clip(shot, image)
                    self._raise_for_api_error(task)
                    remote_task_id = _field(_field(task, "output"), "task_id")
                try:
                    downloaded = self._await_clip(service, task)
                except ProviderResponseError:
                    # A resumed task that failed or expired is resubmitted once
                    # within this attempt.
                    if not resumed:
                        raise
                    remote_task_id = None
                    task = self._submit_clip(shot, image)
                    self._raise_for_api_error(task)
                    remote_task_id = _field(_field(task, "output"), "task_id")
                    downloaded = self._await_clip(service, task)

                temporary = target.with_name(f"{shot.clip_filename}.tmp.mp4")
                self._archive_existing(request.task_id, target)
                temporary.write_bytes(downloaded["video_bytes"])
                try:
                    probe = self._validate_clip(
                        temporary,
                        timeout=DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS,
                    )
                    # A clip far shorter than requested would make the concat
                    # stage freeze a single frame for most of the slot; treat it
                    # as a failed generation instead.
                    if probe.duration_seconds < max(1.0, shot.duration * 0.5):
                        raise RuntimeError(
                            f"shot {shot.scene_id} clip is {probe.duration_seconds:.1f}s, "
                            f"expected about {shot.duration}s"
                        )
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
                temporary.replace(target)
                digest = hashlib.sha256(downloaded["video_bytes"]).hexdigest()
                remote_task_id = downloaded["remote_task_id"] or remote_task_id
                return {
                    "scene_id": shot.scene_id,
                    "sequence": shot.sequence,
                    "path": str(target),
                    "filename": target.name,
                    "content_hash": digest,
                    "image_content_hash": image_hash,
                    "plan_hash": plan_hash,
                    "remote_task_id": remote_task_id,
                    "request_id": downloaded["request_id"],
                    "duration_seconds": round(probe.duration_seconds, 3),
                    "status": "ready",
                    "error": None,
                    "attempts": attempt,
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                }
            except Exception as exc:
                last_error = exc
        error = str(last_error)
        return {
            "scene_id": shot.scene_id,
            "plan_hash": plan_hash,
            "image_content_hash": image_hash,
            "remote_task_id": remote_task_id,
            "status": "failed",
            "error": error,
            "attempts": self.video_max_attempts,
            "elapsed_seconds": round(time.monotonic() - started, 2),
        }

    # -- orchestration -----------------------------------------------------
    def _previous_shots(self, task_id: str) -> dict[str, dict]:
        path = self.store.path_for(task_id, MANIFEST_NAME)
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        # Only the nested asset records are reusable state; the top-level plan
        # fields are always rebuilt from the current storyboard.
        return {
            str(shot.get("scene_id")): {
                "image": shot.get("image"),
                "clip": shot.get("clip"),
            }
            for shot in payload.get("shots") or []
            if isinstance(shot, dict) and shot.get("scene_id")
        }

    def _write_shots_manifest(
        self,
        request: VideoRequest,
        shots: list[Shot],
        records: dict[str, dict],
        source_duration: float,
    ) -> None:
        path = self.store.path_for(request.task_id, MANIFEST_NAME)
        _write_manifest(
            path,
            [
                {
                    "scene_id": shot.scene_id,
                    "sequence": shot.sequence,
                    "source_sequences": list(shot.source_sequences),
                    "duration": shot.duration,
                    "timeline_seconds": shot.slot_seconds,
                    "image_prompt": shot.image_prompt,
                    "motion_prompt": shot.motion_prompt,
                    "image": (records.get(shot.scene_id) or {}).get("image"),
                    "clip": (records.get(shot.scene_id) or {}).get("clip"),
                }
                for shot in shots
            ],
            source_duration,
            float(request.audio_asset.get("duration_seconds", 0) or 0),
        )

    def _prepare(self, request: VideoRequest) -> tuple[float, list[Shot], dict[str, dict]]:
        previous = self._previous_shots(request.task_id)
        try:
            narration_duration = float(request.audio_asset.get("duration_seconds", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise ProviderResponseError("audio asset duration is not a number") from exc
        if not math.isfinite(narration_duration) or narration_duration <= 0:
            raise ProviderResponseError(
                "audio asset duration must be a finite positive number"
            )
        if narration_duration > MAX_NARRATION_SECONDS:
            raise ProviderResponseError(
                f"audio asset duration {narration_duration:.1f}s exceeds "
                f"{MAX_NARRATION_SECONDS:.0f}s; refusing to plan shots"
            )
        shots = allocate_shots(
            request.content,
            narration_duration,
            min_seconds=self.min_duration_seconds,
            max_seconds=self.max_duration_seconds,
        )
        records: dict[str, dict] = {
            shot.scene_id: dict(previous.get(shot.scene_id) or {}) for shot in shots
        }
        return narration_duration, shots, records

    @staticmethod
    def _shot_payload(shot: Shot, record: dict) -> dict:
        return {
            "scene_id": shot.scene_id,
            "sequence": shot.sequence,
            "source_sequences": list(shot.source_sequences),
            "duration": shot.duration,
            "slot_seconds": shot.slot_seconds,
            "timeline_seconds": shot.slot_seconds,
            "narration": shot.narration,
            "subtitle": shot.subtitle,
            "image_prompt": shot.image_prompt,
            "motion_prompt": shot.motion_prompt,
            "image": record.get("image"),
            "clip": record.get("clip"),
        }

    def render_first_frames(
        self,
        request: VideoRequest,
        *,
        only_shots: set[str] | None = None,
        force: bool = False,
    ) -> dict:
        """Gate 2: generate (or reuse) every shot's first frame and stop."""
        _narration_duration, shots, records = self._prepare(request)
        targets = [shot for shot in shots if only_shots is None or shot.scene_id in only_shots]
        # Resolve the image capability before spawning threads so one missing
        # configuration surfaces once, not once per shot.
        self._images()
        guard = RateLimitGuard(
            max_retries=self.rate_limit_max_retries,
            max_consecutive=self.rate_limit_max_consecutive,
            base_seconds=self.rate_limit_base_seconds,
            max_seconds=self.rate_limit_max_seconds,
            sleep=self.sleep,
            jitter=self.jitter,
        )
        with ThreadPoolExecutor(max_workers=self.image_concurrency) as pool:
            futures = {
                pool.submit(
                    self._ensure_first_frame,
                    request,
                    shot,
                    records[shot.scene_id],
                    guard=guard,
                    force=force,
                ): shot
                for shot in targets
            }
            for future in as_completed(futures):
                shot = futures[future]
                records[shot.scene_id]["image"] = future.result()
        failed_images = [
            shot.scene_id
            for shot in targets
            if (records[shot.scene_id].get("image") or {}).get("status") != "ready"
        ]
        self._write_shots_manifest(request, shots, records, 0.0)
        if failed_images:
            message, retry_after = self._failure_summary(
                "image", failed_images, records, len(targets)
            )
            raise ShotRenderError(
                message,
                shots=[self._shot_payload(shot, records[shot.scene_id]) for shot in shots],
                retry_after_seconds=retry_after,
            )
        return {
            "provider": self.provider_name,
            "shots": [self._shot_payload(shot, records[shot.scene_id]) for shot in shots],
            "narration_duration_seconds": _narration_duration,
        }

    @staticmethod
    def _failure_summary(
        kind: str,
        failed_ids: list[str],
        records: dict[str, dict],
        total: int,
    ) -> tuple[str, float | None]:
        """Compact task-facing error; per-shot details stay in the manifest."""
        sample = "、".join(failed_ids[:5])
        if len(failed_ids) > 5:
            sample += f" 等 {len(failed_ids)} 个"
        codes = sorted(
            {
                ((records.get(scene) or {}).get(kind) or {}).get("error_code")
                or "GENERATION"
                for scene in failed_ids
            }
        )
        delays = [
            ((records.get(scene) or {}).get(kind) or {}).get("retry_after_seconds")
            for scene in failed_ids
        ]
        delays = [float(delay) for delay in delays if delay is not None]
        retry_after = min(delays) if delays else None
        first_error = str(
            ((records.get(failed_ids[0]) or {}).get(kind) or {}).get("error") or ""
        )[:180]
        detail = f"；{first_error}" if first_error else ""
        if retry_after is not None:
            next_time = (datetime.now(UTC) + timedelta(seconds=retry_after)).isoformat()
            timing = f"；错误码 {','.join(codes)}；下一次可重试时间 {next_time}"
        else:
            timing = f"；错误码 {','.join(codes)}"
        label = "首帧生成失败" if kind == "image" else "图生视频失败"
        return (
            f"{label}：{len(failed_ids)}/{total} 个镜头（{sample}）{detail}"
            f"{timing}；逐镜头详情已保存，可只重试失败镜头"
        ), retry_after

    def render_video(
        self,
        request: VideoRequest,
        *,
        only_shots: set[str] | None = None,
        force: bool = False,
    ) -> dict:
        """Gate 3: turn approved first frames into clips and a silent track."""
        self._ensure_media_tools()
        _narration_duration, shots, records = self._prepare(request)
        missing = [
            shot.scene_id
            for shot in shots
            if not (
                (records[shot.scene_id].get("image") or {}).get("status") == "ready"
                and (records[shot.scene_id].get("image") or {}).get("path")
                and Path(records[shot.scene_id]["image"]["path"]).is_file()
            )
        ]
        if missing:
            raise ShotRenderError(
                f"首帧缺失：{', '.join(missing)}；请先完成并通过首帧审核"
            )
        targets = [shot for shot in shots if only_shots is None or shot.scene_id in only_shots]
        with ThreadPoolExecutor(max_workers=self.video_concurrency) as pool:
            futures = {
                pool.submit(
                    self._ensure_clip,
                    request,
                    shot,
                    records[shot.scene_id],
                    force=force,
                ): shot
                for shot in targets
            }
            for future in as_completed(futures):
                shot = futures[future]
                records[shot.scene_id]["clip"] = future.result()
        failed_clips = [
            shot.scene_id
            for shot in targets
            if (records[shot.scene_id].get("clip") or {}).get("status") != "ready"
        ]
        if failed_clips:
            # Never compose a partial film: keep the completed shots and stop
            # before touching the previous valid video.source.mp4.
            self._write_shots_manifest(request, shots, records, 0.0)
            message, retry_after = self._failure_summary(
                "clip", failed_clips, records, len(targets)
            )
            raise ShotRenderError(
                message,
                shots=[self._shot_payload(shot, records[shot.scene_id]) for shot in shots],
                retry_after_seconds=retry_after,
            )

        self._write_shots_manifest(request, shots, records, 0.0)
        source_path = self.store.path_for(request.task_id, "video.source.mp4")
        self._archive_existing(request.task_id, source_path)
        clips = [Path(records[shot.scene_id]["clip"]["path"]) for shot in shots]
        concat_report = self._assembler().concat(
            clips=clips,
            durations=[shot.slot_seconds for shot in shots],
            output=source_path,
            timeout=self.timeout_seconds,
        )
        self._write_shots_manifest(
            request, shots, records, concat_report.duration_seconds
        )
        return {
            "provider": self.provider_name,
            "model": self.model,
            "path": str(source_path),
            "filename": source_path.name,
            "mime_type": "video/mp4",
            "duration_seconds": concat_report.duration_seconds,
            "size_bytes": getattr(concat_report, "size_bytes", None)
            or source_path.stat().st_size,
            "resolution": self.resolution,
            "ratio": self.ratio,
            "fps": self.settings.app_video_fps,
            "has_audio": False,
            "shots": [self._shot_payload(shot, records[shot.scene_id]) for shot in shots],
        }

    def mux_final(self, request: VideoRequest) -> dict:
        """Gate 5: attach narration and subtitles to the approved picture track."""
        self._ensure_media_tools()
        audio_path = self.store.resolve_existing(request.audio_asset["path"])
        subtitle_path = self.store.resolve_existing(request.audio_asset["subtitle_path"])
        source_path = self.store.path_for(request.task_id, "video.source.mp4")
        if not source_path.is_file():
            raise ProviderResponseError("silent video track is missing; run the video stage first")
        output_path = self.store.path_for(request.task_id, "video.mp4")
        self._archive_existing(request.task_id, output_path)
        report = self._assembler().assemble(
            source_video=source_path,
            audio=audio_path,
            subtitles=subtitle_path,
            output=output_path,
            timeout=self.timeout_seconds,
        )
        manifest_path = self.store.path_for(request.task_id, MANIFEST_NAME)
        manifest_shots: list[dict] = []
        duration = report.duration_seconds
        if manifest_path.is_file():
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest_shots = list(payload.get("shots") or [])
                duration = payload.get("source_duration_seconds") or duration
            except (OSError, ValueError):
                manifest_shots = []
        return {
            "provider": self.provider_name,
            "model": self.model,
            "remote_task_id": None,
            "request_id": None,
            "path": str(output_path),
            "filename": output_path.name,
            "source_path": str(source_path),
            "source_provider": self.provider_name,
            "mime_type": "video/mp4",
            "duration_seconds": report.duration_seconds,
            "size_bytes": report.size_bytes,
            "resolution": self.resolution,
            "ratio": self.ratio,
            "fps": self.settings.app_video_fps,
            "audio_attached": report.has_audio,
            "scene_count": len(request.content.get("scenes") or []),
            "shot_manifest": {
                "scene_count": len(manifest_shots),
                "duration_seconds": duration,
                "shots": manifest_shots,
            },
        }

    def render(self, request: VideoRequest) -> dict:
        """Backward-compatible full render used by legacy callers and tests."""
        self.render_first_frames(request)
        self.render_video(request)
        return self.mux_final(request)


class FfmpegVideoProvider:
    provider_name = "ffmpeg"

    def __init__(
        self,
        *,
        binary: str = "ffmpeg",
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        timeout_seconds: float = 600.0,
        store: ArtifactStore | None = None,
    ) -> None:
        self.binary = binary
        self.width = width
        self.height = height
        self.fps = fps
        self.timeout_seconds = timeout_seconds
        self.store = store or ArtifactStore()

    def render(self, request: VideoRequest) -> dict:
        executable = shutil.which(self.binary)
        if executable is None:
            raise RuntimeError(f"FFmpeg executable not found: {self.binary}")
        audio_path = self.store.resolve_existing(request.audio_asset["path"])
        subtitle_path = self.store.resolve_existing(request.audio_asset["subtitle_path"])
        output_path = self.store.path_for(request.task_id, "video.mp4")
        temporary_path = self.store.path_for(request.task_id, "video.tmp.mp4")
        duration = max(float(request.audio_asset.get("duration_seconds", 1)), 0.1)
        scenes = request.content.get("scenes") or [
            {"visual_prompt": request.content.get("title", "video")}
        ]
        scene_weights = [
            max(len(scene.get("narration") or scene.get("subtitle") or ""), 1)
            for scene in scenes
        ]
        total_weight = sum(scene_weights)
        command = [executable, "-y"]
        for scene, weight in zip(scenes, scene_weights, strict=True):
            digest = hashlib.sha256(
                (scene.get("visual_prompt") or "scene").encode("utf-8")
            ).digest()
            color = "".join(f"{32 + channel % 160:02x}" for channel in digest[:3])
            scene_duration = duration * weight / total_weight
            command.extend(
                [
                    "-f", "lavfi", "-i",
                    f"color=c=0x{color}:s={self.width}x{self.height}:"
                    f"r={self.fps}:d={scene_duration}",
                ]
            )
        audio_index = len(scenes)
        subtitle_index = audio_index + 1
        command.extend(["-i", str(audio_path), "-i", str(subtitle_path)])
        if len(scenes) == 1:
            video_map = "0:v:0"
        else:
            inputs = "".join(f"[{index}:v:0]" for index in range(len(scenes)))
            command.extend(
                ["-filter_complex", f"{inputs}concat=n={len(scenes)}:v=1:a=0[video]"]
            )
            video_map = "[video]"
        command.extend(
            [
                "-map", video_map,
                "-map", f"{audio_index}:a:0",
                "-map", f"{subtitle_index}:s:0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                "-c:a", "aac", "-c:s", "mov_text",
                "-metadata:s:s:0", "language=chi",
                "-shortest", "-movflags", "+faststart",
                str(temporary_path),
            ]
        )
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=self.timeout_seconds, check=False
        )
        if completed.returncode != 0:
            message = completed.stderr.strip().splitlines()[-1] if completed.stderr else "unknown"
            raise MediaPostprocessError(f"FFmpeg rendering failed: {message}")
        temporary_path.replace(output_path)
        return {
            "provider": self.provider_name,
            "path": str(output_path),
            "filename": output_path.name,
            "mime_type": "video/mp4",
            "duration_seconds": duration,
            "size_bytes": output_path.stat().st_size,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "scene_count": len(scenes),
        }


def get_video_provider(settings: Settings | None = None) -> VideoProvider:
    settings = settings or get_settings()
    if settings.app_video_provider == "mock":
        raise ProviderConfigurationError(
            "APP_VIDEO_PROVIDER=mock is no longer supported; configure a real provider or "
            "leave it empty to disable the capability"
        )
    if settings.app_video_provider == "dashscope":
        api_key = (
            settings.dashscope_api_key.get_secret_value()
            if settings.dashscope_api_key
            else ""
        )
        return DashScopeVideoProvider(
            api_key=api_key,
            model=settings.app_video_model,
            base_url=settings.app_dashscope_base_url,
            resolution=settings.app_video_resolution,
            ratio=settings.app_video_ratio,
            duration_seconds=settings.app_video_duration_seconds,
            min_duration_seconds=settings.app_video_min_duration_seconds,
            max_duration_seconds=settings.app_video_max_duration_seconds,
            image_max_attempts=settings.app_image_max_attempts,
            video_max_attempts=settings.app_video_max_attempts,
            image_concurrency=settings.app_image_max_concurrency,
            video_concurrency=settings.app_video_max_concurrency,
            prompt_extend=settings.app_video_prompt_extend,
            watermark=settings.app_video_watermark,
            timeout_seconds=settings.app_video_timeout_seconds,
            settings=settings,
        )
    if settings.app_video_provider == "ffmpeg":
        return FfmpegVideoProvider(
            binary=settings.app_ffmpeg_binary,
            width=settings.app_video_width,
            height=settings.app_video_height,
            fps=settings.app_video_fps,
            timeout_seconds=settings.app_video_timeout_seconds,
        )
    if not settings.app_video_provider:
        raise ProviderConfigurationError(
            "APP_VIDEO_PROVIDER is empty; the video capability is disabled"
        )
    raise ProviderConfigurationError(
        f"Unsupported APP_VIDEO_PROVIDER: {settings.app_video_provider}"
    )
