"""Bounded OpenCV media probe used before a source reaches the analysis queue."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, FrozenSet

import cv2
import numpy as np


@dataclass(frozen=True)
class ProbeSettings:
    max_duration_s: float = 600.0
    max_width: int = 3840
    max_height: int = 2160
    fps_fallback: float = 25.0
    allow_fps_fallback: bool = True
    allowed_containers: FrozenSet[str] = field(default_factory=lambda: frozenset({"mp4", "mov", "avi"}))
    allowed_codecs: FrozenSet[str] = field(
        default_factory=lambda: frozenset({"mp4v", "fmp4", "avc1", "h264", "x264", "xvid", "divx", "mjpg", "jpeg"})
    )

    def __post_init__(self) -> None:
        if self.max_duration_s <= 0 or self.max_width <= 0 or self.max_height <= 0 or self.fps_fallback <= 0:
            raise ValueError("probe limits and fps fallback must be positive")
        if not self.allowed_containers or not self.allowed_codecs:
            raise ValueError("probe container and codec allow-lists must not be empty")


class MediaProbeError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ProbeResult:
    container: str
    codec: str
    fps: float
    fps_fallback_used: bool
    width: int
    height: int
    frame_count: int
    duration_s: float
    preview_frame: np.ndarray


def probe_video(
    path: str | Path,
    settings: ProbeSettings | None = None,
    *,
    progress: Callable[[int, int], None] | None = None,
    scene_samples: list[np.ndarray] | None = None,
) -> ProbeResult:
    """Inspect file signature, decode every frame, and retain the first frame.

    The declared filename and MIME type are intentionally not used to infer the
    media type. Duration and frame-count limits use successfully decoded frames:
    container frame-count estimates may include a presentation timestamp offset.
    """

    settings = settings or ProbeSettings()
    source = Path(path)
    try:
        with source.open("rb") as media:
            header = media.read(16)
    except OSError as exc:
        raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Uploaded video cannot be read") from exc
    container = _container_from_header(header)
    if container is None:
        # A known-looking video suffix with no valid container signature is a
        # corrupt or mislabeled upload; do not trust that suffix as proof.
        raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Uploaded video has no supported container signature")
    if container not in settings.allowed_containers:
        raise MediaProbeError("UPLOAD_REJECTED_FORMAT", "Video container is not allowed")

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        capture.release()
        raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Video decoder could not open the upload")
    try:
        fps_value = float(capture.get(cv2.CAP_PROP_FPS))
        fps_fallback_used = not math.isfinite(fps_value) or fps_value <= 0
        if fps_fallback_used and not settings.allow_fps_fallback:
            raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Video frame rate is missing or invalid")
        fps = settings.fps_fallback if fps_fallback_used else fps_value
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if width <= 0 or height <= 0:
            raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Video dimensions are missing or invalid")
        long_edge_limit = max(settings.max_width, settings.max_height)
        short_edge_limit = min(settings.max_width, settings.max_height)
        if max(width, height) > long_edge_limit or min(width, height) > short_edge_limit:
            raise MediaProbeError("UPLOAD_REJECTED_RESOLUTION", "Video resolution exceeds the configured limit")

        codec = _codec_name(capture.get(cv2.CAP_PROP_FOURCC))
        if codec not in settings.allowed_codecs:
            raise MediaProbeError("UPLOAD_REJECTED_FORMAT", "Video codec is not allowed")

        max_frames = max(1, int(math.ceil(settings.max_duration_s * fps)))

        # Reported counts are only hints for spacing samples, never validation.
        sample_indices = set()
        if scene_samples is not None:
            estimate = capture.get(cv2.CAP_PROP_FRAME_COUNT)
            count = min(int(estimate), max_frames) if math.isfinite(estimate) and estimate > 0 else max_frames
            sample_indices = set(np.linspace(1, count, 7, dtype=int))
        preview = None
        decoded = 0
        last_update = time.monotonic()
        if progress:
            progress(0, max_frames)
        # grab() still advances the decoder through every frame (including
        # inter-frame dependencies). Only retrieve() converts pixels into a BGR
        # array; skip conversion outside the preview and selected samples.
        while capture.grab():
            decoded += 1
            if decoded > max_frames:
                raise MediaProbeError("UPLOAD_REJECTED_DURATION", "Video exceeds the configured duration limit")
            if preview is None or decoded in sample_indices:
                ok, frame = capture.retrieve()
                if not ok or frame is None or frame.size == 0:
                    if preview is None:
                        raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Video contains an undecodable frame")
                else:
                    if preview is None:
                        preview = frame.copy()
                    if scene_samples is not None:
                        scale = min(1.0, 1280 / max(frame.shape[:2]))
                        size = tuple(max(1, round(n * scale)) for n in frame.shape[1::-1])
                        scene_samples.append(cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
            if progress:
                now = time.monotonic()
                if now - last_update >= 2.0:
                    progress(decoded, max_frames)
                    last_update = now

        if decoded == 0 or preview is None:
            raise MediaProbeError("UPLOAD_REJECTED_CORRUPT", "Video contains no decodable frames")
        duration = decoded / fps
        if duration > settings.max_duration_s + (1.0 / fps):
            raise MediaProbeError("UPLOAD_REJECTED_DURATION", "Video exceeds the configured duration limit")
        if progress:
            progress(decoded, max_frames)
        return ProbeResult(
            container=container,
            codec=codec,
            fps=fps,
            fps_fallback_used=fps_fallback_used,
            width=width,
            height=height,
            frame_count=decoded,
            duration_s=duration,
            preview_frame=preview,
        )
    finally:
        capture.release()


def _container_from_header(header: bytes) -> str | None:
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI ":
        return "avi"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        brand = header[8:12].lower()
        return "mov" if brand in {b"qt  "} else "mp4"
    return None


def _codec_name(raw: float) -> str:
    value = int(raw)
    return "".join(chr((value >> (8 * index)) & 0xFF) for index in range(4)).strip("\x00 ").lower()
