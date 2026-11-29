"""Deterministic asset intake: size limits, magic-byte decode checks, hashing.

The client-declared MIME type is never trusted; detection uses file signatures
and format parsers. Heavy media probing (ffprobe) is layered on by
``media_postprocess`` for publish-time validation.
"""

import hashlib
import io
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_AUDIO_BYTES = 100 * 1024 * 1024
MAX_VIDEO_BYTES = 4 * 1024 * 1024 * 1024

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"


@dataclass(frozen=True)
class ProbeResult:
    mime_type: str
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    audio_present: bool | None = None


class AssetValidationError(ValueError):
    pass


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        raise AssetValidationError("Not a valid PNG image")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    stream = io.BytesIO(data)
    if stream.read(2) != b"\xff\xd8":
        raise AssetValidationError("Not a valid JPEG image")
    while True:
        marker_prefix = stream.read(1)
        if not marker_prefix:
            break
        if marker_prefix != b"\xff":
            continue
        marker = stream.read(1)
        if not marker:
            break
        code = marker[0]
        if code in {0xD8, 0xD9} or 0xD0 <= code <= 0xD7:
            continue
        length_bytes = stream.read(2)
        if len(length_bytes) < 2:
            break
        (length,) = struct.unpack(">H", length_bytes)
        if length < 2:
            break
        if code in {0xC0, 0xC1, 0xC2, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            segment = stream.read(length - 2)
            if len(segment) < 5:
                break
            height, width = struct.unpack(">HH", segment[1:5])
            return width, height
        stream.seek(length - 2, io.SEEK_CUR)
    raise AssetValidationError("JPEG dimensions not found; file may be truncated")


def probe_asset(data: bytes, filename: str) -> ProbeResult:
    """Validate decodability and return trusted metadata."""
    if not data:
        raise AssetValidationError("Empty file")
    if data.startswith(PNG_SIGNATURE):
        width, height = _png_dimensions(data)
        return ProbeResult(mime_type="image/png", width=width, height=height)
    if data.startswith(JPEG_SIGNATURE):
        width, height = _jpeg_dimensions(data)
        return ProbeResult(mime_type="image/jpeg", width=width, height=height)
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(data), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
        except wave.Error as exc:
            raise AssetValidationError(f"Not a decodable WAV file: {exc}") from exc
        return ProbeResult(
            mime_type="audio/wav", duration_seconds=duration, audio_present=True
        )
    if len(data) > 12 and data[4:8] == b"ftyp":
        return ProbeResult(mime_type="video/mp4")
    raise AssetValidationError(f"Unsupported or unrecognized file type: {filename}")


def limit_for(mime_type: str) -> int:
    if mime_type.startswith("image/"):
        return MAX_IMAGE_BYTES
    if mime_type.startswith("audio/"):
        return MAX_AUDIO_BYTES
    return MAX_VIDEO_BYTES


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
