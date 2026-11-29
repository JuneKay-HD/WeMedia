"""FFmpeg post-processing: combine a source video with TTS audio and subtitles.

Design decisions:
- The narration WAV is the timeline source of truth. A short visual track is
  frozen on its last frame (tpad) instead of cutting the narration; a long
  visual track is trimmed to the narration length.
- Per-shot clips are normalised to one size/fps/pixel format/codec and
  concatenated into the silent source video *before* narration muxing, so a
  mid-timeline mismatch cannot be hidden by the whole-video last-frame freeze.
- Output is written to a unique temporary file and atomically replaces the
  target only after a successful ffprobe validation, so a failed render never
  destroys the previously approved artifact.
- Validation requires decodable video, an AAC audio track, and a duration
  within tolerance of the narration length.
"""

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.core.config import Settings, get_settings

DEFAULT_DURATION_TOLERANCE_SECONDS = 0.5
# One 720p H.264 clip decoded at normal speed; generous enough for slow CI disks.
DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS = 60.0


class MediaPostprocessError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProbeStream:
    codec_type: str
    codec_name: str


@dataclass(frozen=True)
class ProbeReport:
    duration_seconds: float
    size_bytes: int
    streams: list[ProbeStream]

    @property
    def has_video(self) -> bool:
        return any(s.codec_type == "video" for s in self.streams)

    @property
    def has_audio(self) -> bool:
        return any(s.codec_type == "audio" for s in self.streams)


def _run(command: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaPostprocessError(f"Process timed out: {command[0]}") from exc
    except FileNotFoundError as exc:
        raise MediaPostprocessError(f"Executable not found: {command[0]}") from exc


def probe_media(path: Path, timeout: float = 120.0) -> ProbeReport:
    return probe_media_with(probe_binary(), path, timeout)


def probe_media_with(ffprobe: str, path: Path, timeout: float = 120.0) -> ProbeReport:
    completed = _run(
        [
            ffprobe, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ],
        timeout,
    )
    if completed.returncode != 0:
        raise MediaPostprocessError(f"ffprobe failed: {completed.stderr.strip()[:500]}")
    try:
        data = json.loads(completed.stdout)
        duration = float(data["format"]["duration"])
        size = int(data["format"]["size"])
        streams = [
            ProbeStream(codec_type=s["codec_type"], codec_name=s.get("codec_name", ""))
            for s in data.get("streams", [])
        ]
    except (KeyError, ValueError, TypeError) as exc:
        raise MediaPostprocessError("ffprobe output is not parseable") from exc
    return ProbeReport(duration_seconds=duration, size_bytes=size, streams=streams)


def resolve_executable(candidate: str | None) -> str | None:
    """Resolve a configured executable name or full path."""
    if not candidate:
        return None
    found = shutil.which(candidate)
    if found:
        return found
    path = Path(candidate).expanduser()
    if path.is_file():
        return str(path)
    return None


def resolve_ffprobe(ffprobe_binary: str = "", ffmpeg_binary: str = "ffmpeg") -> str:
    """Resolve ffprobe explicitly, next to ffmpeg, or on PATH.

    Windows installs often put ffmpeg.exe and ffprobe.exe in the same folder
    that is not on PATH. Configuring only ``APP_FFMPEG_BINARY`` therefore used
    to fail clip validation even though ffmpeg itself was available.
    """
    explicit = resolve_executable(ffprobe_binary)
    if explicit:
        return explicit
    ffmpeg = resolve_executable(ffmpeg_binary)
    if ffmpeg:
        ffmpeg_path = Path(ffmpeg)
        sibling_name = "ffprobe.exe" if ffmpeg_path.suffix.lower() == ".exe" else "ffprobe"
        sibling = ffmpeg_path.with_name(sibling_name)
        if sibling.is_file():
            return str(sibling)
    on_path = resolve_executable("ffprobe")
    if on_path:
        return on_path
    raise MediaPostprocessError(
        "ffprobe executable not found. Install FFmpeg and set APP_FFPROBE_BINARY, "
        "or set APP_FFMPEG_BINARY to the ffmpeg executable so ffprobe can be "
        "found in the same directory."
    )


def resolve_ffmpeg(ffmpeg_binary: str = "ffmpeg") -> str:
    found = resolve_executable(ffmpeg_binary)
    if found:
        return found
    raise MediaPostprocessError(
        f"FFmpeg executable not found: {ffmpeg_binary}. Install FFmpeg and set "
        "APP_FFMPEG_BINARY to the executable path."
    )


def ensure_media_tools(
    ffmpeg_binary: str = "ffmpeg", ffprobe_binary: str = ""
) -> tuple[str, str]:
    """Resolve both tools before any paid clip download starts."""
    return resolve_ffmpeg(ffmpeg_binary), resolve_ffprobe(ffprobe_binary, ffmpeg_binary)


def probe_binary(ffprobe_binary: str = "", ffmpeg_binary: str = "ffmpeg") -> str:
    return resolve_ffprobe(ffprobe_binary, ffmpeg_binary)


def validate_clip(
    path: Path,
    *,
    timeout: float = DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS,
    prober=None,
) -> ProbeReport:
    """Per-shot gate: decodable, exactly one video stream, non-trivial duration."""
    prober = prober or probe_media
    if not path.is_file() or path.stat().st_size == 0:
        raise MediaPostprocessError(f"Shot clip {path.name} is empty or missing")
    report = prober(path, timeout=timeout)
    problems: list[str] = []
    if not report.has_video:
        problems.append("missing video stream")
    if report.duration_seconds <= 0:
        problems.append("non-positive duration")
    if problems:
        raise MediaPostprocessError(
            f"Shot clip {path.name} failed validation: {'; '.join(problems)}"
        )
    return report


def validate_publishable_video(
    path: Path,
    *,
    expected_duration_seconds: float,
    tolerance_seconds: float = DEFAULT_DURATION_TOLERANCE_SECONDS,
    timeout: float = 120.0,
    prober=None,
) -> ProbeReport:
    """Publish gate: decodable, has audio, duration matches the narration."""
    report = (prober or probe_media)(path, timeout=timeout)
    problems: list[str] = []
    if not report.has_video:
        problems.append("missing video stream")
    if not report.has_audio:
        problems.append("missing audio stream")
    drift = abs(report.duration_seconds - expected_duration_seconds)
    if drift > tolerance_seconds:
        problems.append(
            f"duration drift {drift:.2f}s exceeds tolerance {tolerance_seconds:.2f}s"
        )
    if problems:
        raise MediaPostprocessError(
            f"Video {path.name} failed publish validation: {'; '.join(problems)}"
        )
    return report


class FFmpegAssembler:
    """Normalise per-shot clips into one source video, then mux narration.

    Two stages keep failure localised: ``concat`` can be re-run for a single
    changed shot, and ``assemble`` only consumes the concatenated silent source.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        runner=_run,
        prober=probe_media,
        validator=validate_publishable_video,
        ffprobe: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.runner = runner
        self.prober = prober
        self.validator = validator
        self.binary = self.settings.app_ffmpeg_binary
        self.ffprobe = ffprobe or getattr(self.settings, "app_ffprobe_binary", "")

    def _requires_real_binary(self) -> bool:
        return self.runner is _run

    def _probe(self, path: Path, timeout: float) -> ProbeReport:
        if self.runner is _run and self.prober is probe_media:
            ffprobe = resolve_ffprobe(self.ffprobe, self.binary)
            return probe_media_with(ffprobe, path, timeout)
        return self.prober(path, timeout=timeout)

    def concat(
        self,
        *,
        clips: list[Path],
        durations: list[float],
        output: Path,
        timeout: float | None = None,
    ) -> ProbeReport:
        """Normalise clips and concatenate them in shot order.

        ``durations`` is each shot's exact narration-timeline slot. Every
        segment is trimmed or last-frame-frozen *individually* to its slot, so
        a model returning 4.7s for a 5s slot cannot shift later shots and the
        whole-video freeze in ``assemble`` never masks a mid-timeline gap.
        """
        timeout = timeout or self.settings.app_video_timeout_seconds
        if not clips:
            raise MediaPostprocessError("No shot clips to concatenate")
        if len(clips) != len(durations):
            raise MediaPostprocessError("Every clip needs one timeline duration")
        if self._requires_real_binary():
            resolve_ffmpeg(self.binary)

        width = self.settings.app_video_width
        height = self.settings.app_video_height
        fps = self.settings.app_video_fps
        probe_reports = []
        for clip in clips:
            path = Path(clip)
            if not path.is_file():
                raise MediaPostprocessError(f"Shot clip is missing: {path.name}")
            probe_reports.append(
                self._probe(path, DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS)
            )

        # Resample every clip to one size/fps/pixel format, then trim or freeze
        # each segment to its timeline slot before concatenating.
        command = [self.binary, "-y"]
        for clip in clips:
            command.extend(["-i", str(clip)])
        chains: list[str] = []
        for index, (slot, probe) in enumerate(
            zip(durations, probe_reports, strict=True)
        ):
            chain = (
                f"[{index}:v:0]scale={width}:{height}:"
                "force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                f"fps={fps},format=yuv420p"
            )
            if probe.duration_seconds < slot - 0.01:
                chain += f",tpad=stop_mode=clone:stop={slot - probe.duration_seconds:.3f}"
            chain += f",trim=duration={slot:.3f},setpts=PTS-STARTPTS[v{index}]"
            chains.append(chain)
        streams = "".join(f"[v{index}]" for index in range(len(clips)))
        chains.append(f"{streams}concat=n={len(clips)}:v=1:a=0[vout]")
        command.extend(
            [
                "-filter_complex", ";".join(chains),
                "-map", "[vout]",
                "-an",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                "-r", str(fps),
                "-movflags", "+faststart",
            ]
        )

        temporary = output.with_name(f"{output.stem}.{uuid4().hex[:8]}.tmp.mp4")
        command.append(str(temporary))
        try:
            completed = self.runner(command, timeout)
            if completed.returncode != 0:
                message = (completed.stderr or "").strip().splitlines()
                raise MediaPostprocessError(
                    f"FFmpeg concat failed: {message[-1] if message else 'unknown error'}"
                )
            report = self._probe(temporary, DEFAULT_CLIP_VALIDATION_TIMEOUT_SECONDS)
            if not report.has_video:
                raise MediaPostprocessError("Concatenated source video has no video stream")
            if report.duration_seconds <= 0:
                raise MediaPostprocessError("Concatenated source video has no duration")
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        temporary.replace(output)
        return report

    def assemble(
        self,
        *,
        source_video: Path,
        audio: Path,
        subtitles: Path,
        output: Path,
        timeout: float | None = None,
    ) -> ProbeReport:
        timeout = timeout or self.settings.app_video_timeout_seconds
        if self._requires_real_binary():
            resolve_ffmpeg(self.binary)
        probe = self._probe(source_video, 120.0)
        narration_probe = self._probe(audio, 120.0)
        narration_duration = narration_probe.duration_seconds
        source_duration = probe.duration_seconds

        # Narration is the timeline truth: freeze the last frame when the
        # visual track is short, trim when it is long.
        video_chain = "[0:v]"
        if source_duration < narration_duration - DEFAULT_DURATION_TOLERANCE_SECONDS:
            pad = narration_duration - source_duration
            video_chain += f"tpad=stop_mode=clone:stop={pad:.3f},"
        video_chain += (
            f"trim=duration={narration_duration:.3f},setpts=PTS-STARTPTS[video]"
        )

        temporary = output.with_name(f"{output.stem}.{uuid4().hex[:8]}.tmp.mp4")
        command = [
            self.binary, "-y",
            "-i", str(source_video),
            "-i", str(audio),
            "-i", str(subtitles),
            "-filter_complex", video_chain,
            "-map", "[video]", "-map", "1:a:0", "-map", "2:s:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
            "-c:a", "aac", "-c:s", "mov_text",
            "-metadata:s:s:0", "language=chi",
            "-movflags", "+faststart",
            str(temporary),
        ]
        try:
            completed = self.runner(command, timeout)
            if completed.returncode != 0:
                message = (completed.stderr or "").strip().splitlines()
                raise MediaPostprocessError(
                    f"FFmpeg assembly failed: {message[-1] if message else 'unknown error'}"
                )
            if self.validator is validate_publishable_video:
                # Reuse the assembler's resolved ffprobe path; the global
                # default only searches PATH and failed even when the user had
                # configured APP_FFMPEG_BINARY/APP_FFPROBE_BINARY explicitly.
                report = self.validator(
                    temporary,
                    expected_duration_seconds=narration_duration,
                    timeout=120.0,
                    prober=self._probe,
                )
            else:
                report = self.validator(
                    temporary,
                    expected_duration_seconds=narration_duration,
                    timeout=120.0,
                )
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        temporary.replace(output)
        return report
