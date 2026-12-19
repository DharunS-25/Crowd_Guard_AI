"""Create private incident evidence from the final overlay pass."""
from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

import cv2
import imageio_ffmpeg

from crowdguard_contracts.results import OverlayManifest, ResultsResponse, ZoneWindowResult

from .live import RANK


@dataclass
class Clip:
    start: int
    stop: int  # exclusive
    events: list[ZoneWindowResult]


def plan_clips(results: ResultsResponse, overlay: OverlayManifest) -> list[Clip]:
    """Keep source-frame boundaries exact, even at fractional frame rates."""
    windows = {(w.zone_id, w.window.index): w for w in results.windows}
    context = max(1, round(5 * overlay.fps))
    limit = max(2 * context, round(20 * overlay.fps))
    previous = {}
    clips: list[Clip] = []
    for entry in sorted(overlay.entries, key=lambda e: (e.frame_end, e.zone_id)):
        rank = RANK.get(entry.level, 0)
        last = previous.get(entry.zone_id, 0)
        previous[entry.zone_id] = rank
        if rank <= last:
            continue
        event = windows[entry.zone_id, entry.window_index]
        trigger = entry.frame_end + 1
        start = max(0, trigger - context)
        stop = min(overlay.frame_count, trigger + context)
        if clips and start <= clips[-1].stop and stop - clips[-1].start <= limit:
            clips[-1].stop = stop
            clips[-1].events.append(event)
        else:
            clips.append(Clip(start, stop, [event]))
    return clips


def _event(row: ZoneWindowResult) -> dict:
    assessment = row.assessment
    values = row.features.values
    return {
        "zone_id": row.zone_id,
        "camera_id": row.camera_id,
        "window": row.window.model_dump(mode="json"),
        "level": assessment.level,
        "assessment_status": assessment.assessment_status,
        "reason_codes": assessment.reason_codes,
        "matched_signals": [s.signal_id for s in row.rule_signals
                            if s.status == "OK" and s.finding == assessment.level],
        "people_count_end": values.get("people_count_end"),
        "density_people_per_m2": values.get("density_people_per_m2"),
    }


@contextmanager
def incident_archive(path: Path, clips: list[Clip], results: ResultsResponse, fps: float):
    """Stream only selected rendered frames. Adjacent clips may share context."""
    if not clips:
        yield None
        return

    pending = iter(enumerate(clips, start=1))
    upcoming = next(pending)
    active = {}
    entries = []
    with ZipFile(path, "w") as archive:
        def record(frame_index, frame):
            nonlocal upcoming
            while upcoming and upcoming[1].start == frame_index:
                number, clip = upcoming
                target = path.with_name(f"incident-{number:03d}.mp4")
                writer = imageio_ffmpeg.write_frames(
                    str(target), (frame.shape[1], frame.shape[0]), fps=fps,
                    pix_fmt_in="bgr24", pix_fmt_out="yuv420p", codec="libx264",
                    quality=5, macro_block_size=2,
                    output_params=["-preset", "veryfast", "-threads", "2", "-movflags", "+faststart"],
                )
                active[target] = (clip, writer)
                writer.send(None)
                upcoming = next(pending, None)
            for target, (clip, writer) in list(active.items()):
                writer.send(frame)
                if frame_index + 1 == clip.stop:
                    writer.close()
                    del active[target]
                    video = cv2.VideoCapture(str(target))
                    try:
                        if not video.isOpened() or int(video.get(cv2.CAP_PROP_FRAME_COUNT)) != clip.stop - clip.start:
                            raise ValueError("Incomplete incident clip")
                    finally:
                        video.release()
                    archive.write(target, target.name)
                    target.unlink()
                    entries.append({
                        "file": target.name, "start_frame": clip.start, "end_frame_exclusive": clip.stop,
                        "start_s": clip.start / fps, "end_s": clip.stop / fps,
                        "events": [_event(event) for event in clip.events],
                    })

        try:
            yield record
            if len(entries) != len(clips):
                raise ValueError("Incident archive is incomplete")
            archive.writestr("incidents.json", json.dumps({
                "schema_version": "incidents.v1", "analysis_id": results.analysis_id,
                "run_id": results.run_id, "fps": fps,
                "policy": results.policy.model_dump(mode="json"), "clips": entries,
            }, indent=2, allow_nan=False))
        finally:
            for _, writer in active.values():
                writer.close()
