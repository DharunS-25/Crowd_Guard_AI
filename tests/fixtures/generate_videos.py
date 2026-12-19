"""Generate deterministic, disposable browser and worker test video fixtures."""

from __future__ import annotations

import argparse
import random
import subprocess
from pathlib import Path

import cv2
import imageio_ffmpeg
import numpy as np


def scene_frames(*, width: int, height: int, count: int, noise: bool = False) -> list[np.ndarray]:
    generator = np.random.default_rng(20261127)
    frames: list[np.ndarray] = []
    for frame_index in range(count):
        if noise:
            frame = generator.integers(0, 256, size=(height, width, 3), dtype=np.uint8)
        else:
            frame = np.full((height, width, 3), (26, 43, 57), dtype=np.uint8)
            cv2.rectangle(frame, (width // 12, height // 8), (width * 11 // 12, height * 7 // 8), (47, 69, 82), 2)
            for person_index in range(9):
                lane = person_index % 3
                row = person_index // 3
                x = (width * (2 + lane * 3) // 10 + frame_index * (1 + lane) * (-1 if lane == 1 else 1)) % (width - 32) + 16
                y = height * (2 + row * 2) // 6
                cv2.circle(frame, (x, y), max(4, width // 55), (215, 185, 130), -1)
                cv2.line(frame, (x, y + 4), (x, y + height // 16), (72, 164, 171), max(2, width // 90))
        frames.append(frame)
    return frames


def write_h264(path: Path, frames: list[np.ndarray], *, width: int, height: int, fps: int) -> None:
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
        "-framerate", str(fps), "-i", "pipe:0", "-frames:v", str(len(frames)),
        "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "0",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
    ]
    raw_video = b"".join(frame.tobytes() for frame in frames)
    completed = subprocess.run(command, input=raw_video, capture_output=True, check=False)
    if completed.returncode:
        raise RuntimeError(completed.stderr.decode("utf-8", errors="replace"))


def generate(output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = output_dir / "tiny.mp4"
    tiny_frames = scene_frames(width=320, height=240, count=30)
    write_h264(ffmpeg, tiny_frames, width=320, height=240, fps=10)
    cv2.imwrite(str(output_dir / "preview.png"), tiny_frames[0])

    short = output_dir / "short.mp4"
    short_frames = scene_frames(width=320, height=240, count=8)
    write_h264(short, short_frames, width=320, height=240, fps=10)

    empty = output_dir / "empty_scene.mp4"
    blank_frames = [np.full((240, 320, 3), (35, 47, 59), dtype=np.uint8) for _ in range(30)]
    write_h264(empty, blank_frames, width=320, height=240, fps=10)

    multi = output_dir / "multi.mp4"
    multi_frames = scene_frames(width=384, height=384, count=40, noise=True)
    write_h264(multi, multi_frames, width=384, height=384, fps=10)
    if not 10 * 1024 * 1024 <= multi.stat().st_size < 15 * 1024 * 1024:
        raise RuntimeError(f"multi.mp4 should create exactly three 5 MiB parts; got {multi.stat().st_size} bytes")

    long = output_dir / "long.mp4"
    long_frames = scene_frames(width=320, height=240, count=120)
    write_h264(long, long_frames, width=320, height=240, fps=10)

    random_source = random.Random(20261127)
    corrupt = output_dir / "corrupt.mp4"
    corrupt.write_bytes(random_source.randbytes(4096))
    text_as_video = output_dir / "text_as.mp4"
    text_as_video.write_text("This is a text document with a video file name.\n", encoding="utf-8")

    return {
        "tiny": ffmpeg,
        "short": short,
        "empty_scene": empty,
        "multi": multi,
        "long": long,
        "corrupt": corrupt,
        "text_as": text_as_video,
        "preview": output_dir / "preview.png",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    generated = generate(args.output_dir.resolve())
    for name, path in generated.items():
        print(f"{name}: {path} ({path.stat().st_size} bytes)")
