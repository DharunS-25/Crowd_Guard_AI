"""CG-05. Profile two authorized indoor videos locally, without queue or S3 access."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stdout
from dataclasses import dataclass
from functools import partial
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter as now
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / p) for p in (".", "apps/worker", "packages/platform", "packages/contracts")]


@dataclass(frozen=True)
class Clip:
    path: Path
    zones: dict


@dataclass(frozen=True)
class Indoor:
    weights: Path
    backend: str
    confidence: float
    device: int
    threads: int

    def __call__(self):
        import cv2
        from crowdguard.indoor_detection import IndoorDetector

        cv2.setNumThreads(self.threads)
        return IndoorDetector(self.weights, self.confidence, self.backend, self.device)


class LocalStore:
    def __init__(self, source, directory):
        self.source = source
        self.directory = directory

    def get_to_file(self, key, path):
        shutil.copyfile(self.source, path)

    def put_file(self, key, path, *, content_type):
        shutil.copyfile(path, self.directory / Path(key).name)

    def delete_prefix(self, prefix):
        # Each store has one prefix. Parent owns cleanup, even on worker failure.
        pass


def _digest(data):
    return hashlib.sha256(repr(data).encode()).hexdigest()


class Profile:
    """Hooks exist only in a dedicated child. Nested spans are not additive."""

    def __init__(self):
        self.times = Counter()
        self.calls = Counter()
        self.stages = {}

    def timed(self, key, fn):
        def measure(*args, **kwargs):
            start = now()
            value = fn(*args, **kwargs)
            self.times[key] += now() - start
            self.calls[key] += 1
            return value
        return measure

    def finish(self, start, stop):
        boundaries = {"setup": start, **self.stages}
        times = list(boundaries.values()) + [stop]
        stages = {key: times[i + 1] - times[i] for i, key in enumerate(boundaries)}
        keys = ("read", "detect", "network", "tracker", "combined_track",
                "overlay_read", "draw", "encoder", "incident_frames")
        return dict(stages_s=stages, timings_s={k: self.times.get(k) for k in keys},
                    calls=self.calls["detect"] or self.calls["combined_track"],
                    network_calls=self.calls["network"], vision_start=self.stages["decode_detect_track"],
                    vision_end=self.stages["features"], first_tracks=_digest(self.tracks[0]),
                    track_digest=_digest(self.tracks))

    @contextmanager
    def instrument(self, worker, detector):
        import cv2
        import imageio_ffmpeg

        begin = worker._AnalysisMonitor.begin_stage
        capture = cv2.VideoCapture
        encode = worker._encode_overlay

        def stage(monitor, name):
            self.stages[name] = now()
            return begin(monitor, name)

        def open_video(*args, **kwargs):
            video = capture(*args, **kwargs)
            key = "overlay_read" if "encode" in self.stages else "read"
            return SimpleNamespace(read=self.timed(key, video.read), get=video.get,
                                   isOpened=video.isOpened, release=video.release)

        def open_encoder(*args, **kwargs):
            writer = imageio_ffmpeg.write_frames(*args, **kwargs)
            return SimpleNamespace(send=self.timed("encoder", writer.send),
                                   close=self.timed("encoder", writer.close))

        def overlay(source, target, processing, manifest, *, record_frame, **kwargs):
            self.tracks = processing.frame_tracks
            if record_frame is not None:
                record_frame = self.timed("incident_frames", record_frame)
            return encode(source, target, processing, manifest, record_frame=record_frame, **kwargs)

        with ExitStack() as stack:
            def replace(obj, name, value):
                stack.enter_context(patch.object(obj, name, value))

            def wrap(obj, name, key):
                replace(obj, name, self.timed(key, getattr(obj, name)))

            replace(worker._AnalysisMonitor, "begin_stage", stage)
            replace(worker, "process_video", partial(worker.process_video, open_capture=open_video))
            replace(cv2, "VideoCapture", open_video)
            replace(worker, "imageio_ffmpeg", SimpleNamespace(write_frames=open_encoder))
            replace(worker, "_encode_overlay", overlay)
            wrap(worker.OverlayRenderer, "render", "draw")
            if hasattr(detector, "detect_for_tracking"):
                wrap(detector, "detect_for_tracking", "detect")
                wrap(detector, "track_detections", "tracker")
                if hasattr(detector.network, "infer"):
                    wrap(detector.network, "infer", "network")
            else:
                wrap(detector, "track", "combined_track")
            yield


def _init_worker(barrier, threads):
    global _barrier
    _barrier = barrier
    os.environ.update(OMP_NUM_THREADS=str(threads), MKL_NUM_THREADS=str(threads),
                      OPENBLAS_NUM_THREADS="1", OPENCV_FOR_THREADS_NUM="1",
                      OPENCV_FFMPEG_THREADS="2", YOLO_OFFLINE="true", YOLO_AUTOINSTALL="false")


def _prepare(clip, directory):
    from crowdguard_contracts.analysis import ZoneConfigCreate
    from crowdguard_platform.db import Database
    from crowdguard_platform.repositories.analyses import AnalysisRepository
    from crowdguard_platform.repositories.artifacts import ArtifactRepository
    from crowdguard_platform.repositories.zones import ZoneConfigRepository
    from crowdguard_worker.probe import probe_video

    db = Database(directory / "isolated.db")
    db.initialize()
    zones = ZoneConfigRepository(db)
    config = zones.create(owner_id="local", config_id="zones",
                          config=ZoneConfigCreate.model_validate(clip.zones))
    start = now()
    probe = probe_video(clip.path)
    probe_s = now() - start
    source = {k: getattr(probe, k) for k in ("duration_s", "fps", "width", "height", "codec", "frame_count")}
    source.update(size_bytes=clip.path.stat().st_size, display_name="input." + probe.container,
                  content_type="video/" + probe.container)
    analyses = AnalysisRepository(db)
    analyses.create(owner_id="local", analysis_id="benchmark", status="processing", source=source,
                    zone_config_id=config.id, zone_config_version=config.version)
    inputs = dict(owner_id="local", analysis_id="benchmark", run_id="isolated",
                  analyses=analyses, zones=zones, artifacts=ArtifactRepository(db),
                  object_store=LocalStore(clip.path, directory), temp_root=directory / "work")
    return inputs, source, probe_s, config.sha256


def _run(clip, directory, factory):
    try:
        from crowdguard_worker import analyze

        directory.mkdir()
        os.environ["YOLO_CONFIG_DIR"] = str(directory)
        inputs, source, probe_s, zone_digest = _prepare(clip, directory)
        load = now()
        # Ultralytics can announce a new settings file on first use. Keep
        # the CLI's default stdout reserved for the machine-readable report.
        with redirect_stdout(sys.stderr):
            detector = factory()
        load_s = now() - load
        profile = Profile()
        previews = []
        with profile.instrument(analyze, detector):
            if _barrier is not None:
                _barrier.wait(timeout=180)
            start = now()
            result = analyze.run_analysis(**inputs, detector=detector, publish_preview=previews.append)
            stop = now()
    except BaseException as exc:
        if _barrier is not None:
            _barrier.abort()
        # AnalysisFailure requires a code and message, but only its message
        # survives exception pickling across a spawn boundary.
        if isinstance(exc, Exception):
            raise RuntimeError(f"Benchmark worker failed ({type(exc).__name__}): {exc}") from exc
        raise

    frames = result.overlay_manifest.frame_count
    if frames != source["frame_count"]:
        raise ValueError("Processed frame count differs from full probe")
    rows = result.results.windows
    measurements = [(w.camera_id, w.zone_id, w.window.index, w.features.values,
                     w.data_quality, w.assessment.level, w.capacity_outlook) for w in rows]
    return dict(pid=os.getpid(), start=start, end=stop, wall_s=stop-start,
                frames=frames, video_s=source["duration_s"], fps=frames/(stop-start),
                probe_s=probe_s, detector_load_s=load_s, detector=detector.version,
                zones_sha256=zone_digest, previews=len(previews), windows=len(rows),
                clips=result.results.incident_clip_count, result_digest=_digest(measurements),
                **profile.finish(start, stop))


def _verify(directory, job):
    from crowdguard_worker.probe import probe_video

    decoded = probe_video(directory / "annotated.mp4").frame_count
    if decoded != job["frames"] or job["calls"] != decoded:
        raise ValueError("Incomplete output or detector pass")
    job["decoded_output"] = decoded
    if job["clips"]:
        with ZipFile(directory / "incident_clips.zip") as archive:
            entries = json.loads(archive.read("incidents.json"))["clips"]
            if len(entries) != job["clips"]:
                raise ValueError("Incomplete incident archive")
            for entry in entries:
                clip = directory / "verify.mp4"
                clip.write_bytes(archive.read(entry["file"]))
                expected = entry["end_frame_exclusive"] - entry["start_frame"]
                if probe_video(clip).frame_count != expected:
                    raise ValueError("Incomplete incident clip")


def _mode(clips, factory, scratch, parallel):
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(2) if parallel else None
    with tempfile.TemporaryDirectory(dir=scratch, prefix="cg05-") as temp:
        paths = [Path(temp) / str(i) for i in range(2)]
        # Fresh process per recording in both modes. No shared trackers or caches.
        start = now()
        with ExitStack() as stack:
            jobs = []
            for clip, path in zip(clips, paths):
                pool = stack.enter_context(ProcessPoolExecutor(
                    1, mp_context=ctx, initializer=_init_worker,
                    initargs=(barrier, getattr(factory, "threads", 2))))
                future = pool.submit(_run, clip, path, factory)
                jobs.append(future if parallel else future.result())
            if parallel:
                jobs = [f.result() for f in jobs]
        cold_s = now() - start
        for path, job in zip(paths, jobs):
            _verify(path, job)

    def overlap(start_key, end_key):
        return max(0.0, min(j[end_key] for j in jobs) - max(j[start_key] for j in jobs))

    shared = overlap("start", "end")
    vision = overlap("vision_start", "vision_end")
    if parallel and (vision <= 0 or jobs[0]["pid"] == jobs[1]["pid"]):
        raise RuntimeError("Two overlapping vision workers required")
    wall = sum(j["wall_s"] for j in jobs) - shared
    frames = sum(j["frames"] for j in jobs)
    duration = sum(j["video_s"] for j in jobs)
    for job in jobs:
        for key in ("start", "end", "vision_start", "vision_end"):
            job[key] -= start
    return dict(jobs=jobs, cold_s=cold_s, wall_s=wall, frames=frames, video_s=duration,
                fps=frames/wall, realtime_factor=duration/wall, overlap_s=shared,
                vision_overlap_s=vision, assessment_to_display_s=None)


def benchmark(clips, factory, *, scratch=None, parallel_first=False):
    if len(clips) != 2 or clips[0].path.samefile(clips[1].path):
        raise ValueError("Provide two distinct recordings")
    modes = ["sequential", "parallel"]
    report = {}
    for mode in reversed(modes) if parallel_first else modes:
        report[mode] = _mode(clips, factory, scratch, mode == "parallel")
        print(f"{mode}: {report[mode]['frames']} frames verified, "
              f"{report[mode]['wall_s']:.2f}s analysis", file=sys.stderr, flush=True)
    seq, par = (report[name] for name in modes)
    keys = ("frames", "windows", "clips", "detector", "zones_sha256", "track_digest", "result_digest")
    report["matching_outputs"] = [all(a[k] == b[k] for k in keys)
                                  for a, b in zip(seq["jobs"], par["jobs"])]
    report["speedup"] = seq["wall_s"] / par["wall_s"]
    report["cold_speedup"] = seq["cold_s"] / par["cold_s"]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", nargs=2, type=Path)
    parser.add_argument("--zones", required=True, nargs=2, type=Path,
                        help="Two ZoneConfigCreate JSON files in video order")
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--backend", required=True, choices=("directml", "opencv"))
    parser.add_argument("--confidence", type=float, default=0.25)
    parser.add_argument("--device", type=int, help="Explicit DirectML adapter index")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--parallel-first", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.backend == "directml" and args.device is None:
        parser.error("Specify --device for DirectML to match the worker adapter")
    if args.device is None:
        args.device = 0
    if not 0 < args.confidence < 1 or args.threads < 1 or args.device < 0:
        parser.error("Invalid confidence, thread count or device")
    if args.output and args.output.exists():
        parser.error("Output already exists")
    clips = [Clip(path.resolve(), json.loads(cfg.read_text(encoding="utf-8-sig")))
             for path, cfg in zip(args.videos, args.zones)]
    detector = Indoor(args.weights.resolve(strict=True), args.backend, args.confidence,
                      args.device, args.threads)
    report = benchmark(clips, detector, parallel_first=args.parallel_first)
    report["settings"] = {k: v for k, v in vars(args).items()
                          if k in ("backend", "device", "threads", "confidence", "parallel_first")}
    output = json.dumps(report, indent=2, allow_nan=False)
    if args.output:
        with args.output.open("x", encoding="utf-8") as file:
            file.write(output + "\n")
    else:
        print(output)


if __name__ == "__main__":
    main()
