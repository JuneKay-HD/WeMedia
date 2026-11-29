"""Normalise a video asset into a broadly compatible MP4 before upload.

The approved source asset must not be modified: it is the artifact the
operator reviewed. The local runner therefore writes a derivative into its
temporary work directory and hands that file to the upstream CLI.

Why this exists
---------------
Douyin's creator upload page reports a generic ``上传失败`` for some files
that are perfectly decodable, including files with an embedded subtitle
track or a non-standard audio layout. Transcoding to one known-good
combination removes those variables:

- MP4 container, H.264 video, yuv420p, 30 fps
- AAC audio, 48 kHz, stereo
- faststart (moov atom before mdat)
- CRF 20, no burned/embedded subtitles, no chapters/data streams

The conversion is deliberately conservative: it keeps the source aspect
ratio and only rounds odd dimensions down to the nearest even value, which
yuv420p requires.
"""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.services.media_postprocess import (
    MediaPostprocessError,
    ProbeReport,
    probe_media_with,
    resolve_ffprobe,
)

TARGET_FPS = 30
TARGET_SAMPLE_RATE = 48000
TARGET_CRF = 20
DEFAULT_TIMEOUT_SECONDS = 600.0


class VideoNormalizationError(RuntimeError):
    pass


@dataclass(frozen=True)
class NormalizedVideo:
    path: Path
    evidence: dict


def normalization_enabled() -> bool:
    """Opt-in only.

    Douyin's parser accepted the approved source MP4 in manual testing while
    the re-encoded derivative still failed, so the desktop runner must upload
    the original asset unless an operator explicitly enables this experiment
    with ``SAU_NORMALIZE_VIDEO=1``.
    """
    value = os.environ.get("SAU_NORMALIZE_VIDEO", "0").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _configured_ffmpeg() -> str:
    for name in ("SAU_FFMPEG", "APP_FFMPEG_BINARY"):
        candidate = os.environ.get(name, "").strip()
        if candidate:
            return candidate
    try:
        from app.core.config import get_settings

        return get_settings().app_ffmpeg_binary or "ffmpeg"
    except Exception:
        return "ffmpeg"


def resolve_ffmpeg() -> str:
    candidate = _configured_ffmpeg()
    found = shutil.which(candidate)
    if found:
        return found
    path = Path(candidate).expanduser()
    if path.is_file():
        return str(path)
    raise VideoNormalizationError(
        f"找不到 FFmpeg（{candidate}）；请安装 FFmpeg 并设置 "
        "APP_FFMPEG_BINARY 或 SAU_FFMPEG"
    )


def _timeout() -> float:
    try:
        configured = float(
            os.environ.get("SAU_TRANSCODE_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
        )
    except ValueError:
        configured = DEFAULT_TIMEOUT_SECONDS
    return max(60.0, configured)


def build_normalize_command(ffmpeg: str, source: Path, output: Path) -> list[str]:
    """The exact transcode command, kept pure so tests can inspect it."""
    return [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        (
            "scale=trunc(iw/2)*2:trunc(ih/2)*2,"
            f"setsar=1,fps={TARGET_FPS},format=yuv420p"
        ),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(TARGET_CRF),
        "-pix_fmt",
        "yuv420p",
        "-profile:v",
        "high",
        "-c:a",
        "aac",
        "-ar",
        str(TARGET_SAMPLE_RATE),
        "-ac",
        "2",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-max_muxing_queue_size",
        "1024",
        str(output),
    ]


def _run(command: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise VideoNormalizationError(
            f"FFmpeg 可执行文件不存在：{command[0]}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoNormalizationError(
            f"视频转码超时（{timeout:.0f}s）；可设置 SAU_TRANSCODE_TIMEOUT_SECONDS"
        ) from exc


def _probe_output(ffmpeg: str, path: Path) -> ProbeReport:
    ffprobe = resolve_ffprobe(
        os.environ.get("APP_FFPROBE_BINARY", "").strip(), ffmpeg
    )
    return probe_media_with(ffprobe, path, timeout=120.0)


def normalize_video_for_upload(
    source: Path,
    workdir: Path,
    *,
    runner=None,
    prober=None,
    ffmpeg: str | None = None,
    timeout: float | None = None,
) -> NormalizedVideo:
    """Transcode ``source`` into ``workdir`` and validate the result.

    Raises :class:`VideoNormalizationError` for every failure. The caller
    treats that as a pre-submission failure, so the job never reports
    ``SUBMITTING`` and the platform is never touched with an unverified file.
    """
    source = Path(source)
    if not source.is_file() or source.stat().st_size == 0:
        raise VideoNormalizationError(f"待转码视频不存在或为空：{source.name}")

    binary = ffmpeg or resolve_ffmpeg()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    output = workdir / f"{source.stem}.normalized.mp4"
    command = build_normalize_command(binary, source, output)
    completed = (runner or _run)(command, timeout or _timeout())
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().splitlines()
        raise VideoNormalizationError(
            "FFmpeg 转码失败："
            + (detail[-1] if detail else f"exit code {completed.returncode}")
        )
    if not output.is_file() or output.stat().st_size == 0:
        raise VideoNormalizationError("FFmpeg 未生成转码后的视频文件")

    try:
        report = (prober or (lambda path: _probe_output(binary, path)))(output)
    except MediaPostprocessError as exc:
        output.unlink(missing_ok=True)
        raise VideoNormalizationError(f"转码结果校验失败：{exc}") from exc

    if not report.has_video:
        output.unlink(missing_ok=True)
        raise VideoNormalizationError("转码结果没有视频轨道")
    if not report.has_audio:
        output.unlink(missing_ok=True)
        raise VideoNormalizationError("转码结果没有音频轨道")

    evidence = {
        "kind": "video_transcoded",
        "source_bytes": source.stat().st_size,
        "output_bytes": output.stat().st_size,
        "duration_seconds": round(report.duration_seconds, 3),
        "video_codecs": [
            stream.codec_name
            for stream in report.streams
            if stream.codec_type == "video"
        ],
        "audio_codecs": [
            stream.codec_name
            for stream in report.streams
            if stream.codec_type == "audio"
        ],
        "target": {
            "container": "mp4",
            "video": "h264",
            "pix_fmt": "yuv420p",
            "fps": TARGET_FPS,
            "audio": "aac",
            "sample_rate": TARGET_SAMPLE_RATE,
            "channels": 2,
            "crf": TARGET_CRF,
            "faststart": True,
        },
    }
    return NormalizedVideo(path=output, evidence=evidence)
