"""Run one complete, owner-scoped video analysis and publish its artifacts."""

from __future__ import annotations

import csv
import json
import logging
import os
import tempfile
import time
from collections import defaultdict, deque
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

import cv2
import imageio_ffmpeg
import numpy as np

from crowdguard_contracts.features import ZONE_WINDOW_FEATURES_V2
from crowdguard.capacity import CapacityTracker
from crowdguard.models.base import CountTrendAdapter
from crowdguard.models.orchestrator import Orchestrator, ProjectionProducer
from crowdguard.overlay import OverlayRenderer, build_overlay_manifest
from crowdguard.processing import AnalysisInput, ProcessingCancelled, ZoneSpec, process_video
from crowdguard.risk.policy import DEFAULT_POLICY_PATH, DecisionPolicy, PolicyError
from crowdguard_contracts.analysis import AnalysisStatus, SourceMetadata, ZoneConfigRef
from crowdguard_contracts.assessment import AssessmentStatus
from crowdguard_contracts.errors import ErrorCode
from crowdguard_contracts.results import (
    ARTIFACT_CONTENT_TYPES,
    ArtifactName,
    FeatureBlock,
    PolicyInfo,
    ResultsResponse,
    ZoneWindowResult,
)
from crowdguard_platform.storage.object_store import ObjectStore

from .artifacts import artifact_metadata, write_manifest
from .control import CheckGate
from .incidents import incident_archive, plan_clips


class AnalysisFailure(RuntimeError):
    """A safe, stable worker failure code with an internal exception cause."""

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(message)
        self.code = code


class AnalysisCancelled(RuntimeError):
    """Cooperative cancellation is terminal and must not be retried as a failure."""

    terminal_status = "cancelled"


@dataclass(frozen=True)
class AnalysisRunResult:
    analysis_id: str
    run_id: str
    results: ResultsResponse
    overlay_manifest: object
    manifest: Mapping[str, object]


@dataclass(frozen=True)
class AnalysisLimits:
    """Configurable worker safeguards; defaults may be overridden by deployment env."""

    job_timeout_s: float = 3600.0
    stage_timeout_s: float = 1800.0
    max_temp_bytes: int = 8 * 1024**3

    def __post_init__(self) -> None:
        if self.job_timeout_s <= 0 or self.stage_timeout_s <= 0 or self.max_temp_bytes <= 0:
            raise ValueError("worker limits must be positive")

    @classmethod
    def from_environment(cls) -> "AnalysisLimits":
        return cls(
            job_timeout_s=float(os.environ.get("CROWDGUARD_JOB_TIMEOUT_S", "3600")),
            stage_timeout_s=float(os.environ.get("CROWDGUARD_STAGE_TIMEOUT_S", "1800")),
            max_temp_bytes=int(os.environ.get("CROWDGUARD_TEMP_MAX_BYTES", str(8 * 1024**3))),
        )


class _AnalysisMonitor:
    def __init__(self, limits: AnalysisLimits):
        self.limits = limits
        self.started = time.monotonic()
        self.stage_started = self.started
        self.stage = "starting"

    def begin_stage(self, stage: str) -> None:
        logging.getLogger(__name__).info("Stage finished stage=%s elapsed_s=%.3f", self.stage, time.monotonic() - self.stage_started)
        self.stage = stage
        self.stage_started = time.monotonic()

    def check(self, work: Path) -> None:
        now = time.monotonic()
        if now - self.started > self.limits.job_timeout_s or now - self.stage_started > self.limits.stage_timeout_s:
            raise AnalysisFailure(ErrorCode.JOB_TIMEOUT, "Worker time limit was exceeded")
        size_bytes = sum(path.stat().st_size for path in work.rglob("*") if path.is_file())
        if size_bytes > self.limits.max_temp_bytes:
            raise AnalysisFailure(ErrorCode.PROCESSING_FAILED, "Worker temporary storage limit was exceeded")


_STAGE_PROGRESS = {
    "download": 0.02,
    "decode_detect_track": 0.10,
    "features": 0.58,
    "model_adapters": 0.62,
    "fusion": 0.70,
    "render": 0.74,
    "encode": 0.78,
    "upload_outputs": 0.94,
    "register": 0.99,
}


def run_analysis(
    *,
    owner_id: str,
    analysis_id: str,
    run_id: str,
    analyses,
    zones,
    artifacts,
    object_store: ObjectStore,
    temp_root: str | Path,
    detector,
    adapters: Iterable[object] | None = None,
    producers: Iterable[object] = (),
    policy_path: str | Path | None = None,
    zone_config_id: str | None = None,
    zone_config_version: int | None = None,
    interval_s: float = 1.0,
    is_cancelled: Callable[[], bool] | None = None,
    limits: AnalysisLimits | None = None,
    publish_preview: Callable | None = None,
) -> AnalysisRunResult:
    """Process a verified source and atomically register its generated outputs."""

    analysis = analyses.get(owner_id=owner_id, analysis_id=analysis_id)
    if analysis is None:
        raise AnalysisFailure(ErrorCode.NOT_FOUND, "Analysis was not found")
    if analysis["status"] == AnalysisStatus.CANCELLED.value:
        raise AnalysisCancelled("analysis was cancelled")
    if analysis["status"] != AnalysisStatus.PROCESSING.value:
        raise AnalysisFailure(ErrorCode.INVALID_STATE, "Analysis is not processing")

    config_id = zone_config_id or analysis.get("zone_config_id")
    config_version = zone_config_version if zone_config_version is not None else analysis.get("zone_config_version")
    zone_config = zones.get(owner_id=owner_id, config_id=config_id, version=config_version) if config_id else None
    if zone_config is None:
        _fail_analysis(analyses, owner_id, analysis_id, ErrorCode.ZONE_CONFIG_INVALID)
        raise AnalysisFailure(ErrorCode.ZONE_CONFIG_INVALID, "Analysis zone configuration is unavailable")

    prefix = f"analyses/{analysis_id}/runs/{run_id}/"
    try:
        monitor = _AnalysisMonitor(limits or AnalysisLimits.from_environment())
        temp_path = Path(temp_root)
        temp_path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="crowdguard-run-", dir=temp_path) as temp_name:
            work = Path(temp_name)

            state_gate = CheckGate()
            disk_gate = CheckGate(seconds=1.0, calls=100)

            def check_control(*, force=False) -> bool:
                if is_cancelled is not None and is_cancelled():
                    raise ProcessingCancelled("analysis cancelled")
                if state_gate.due(force=force):
                    _check_cancelled(analyses, owner_id, analysis_id, None)
                if disk_gate.due(force=force):
                    monitor.check(work)
                return False

            def begin_stage(stage: str) -> None:
                monitor.begin_stage(stage)
                _set_stage(analyses, owner_id, analysis_id, stage)
                check_control(force=True)

            source_path = work / "source-video"
            begin_stage("download")
            try:
                object_store.get_to_file(f"uploads/{analysis_id}/source", source_path)
            except Exception as exc:
                raise AnalysisFailure(ErrorCode.PROCESSING_FAILED, "Analysis source could not be downloaded") from exc

            source_record = analysis.get("source") or {}
            check_control()
            if source_record.get("size_bytes") is not None and source_path.stat().st_size != int(source_record["size_bytes"]):
                raise AnalysisFailure(ErrorCode.PROCESSING_FAILED, "Analysis source size does not match its verified metadata")

            request = AnalysisInput(
                source=source_path,
                zones=[
                    ZoneSpec(zone_id=item.zone_id, points=item.points,
                             # Ignore malformed legacy limits before CSV conversion can truncate them.
                             capacity=item.capacity if item.capacity and item.capacity.is_integer()
                             and len((item.capacity_source or "").strip()) >= 3 else None,
                             floor_area_m2=item.floor_area_m2, area_source=item.area_source,
                             expected_direction=item.expected_direction)
                    for item in zone_config.zones
                ],
                extended_features=True,
                camera_id=zone_config.camera_id,
                interval_s=interval_s,
                progress_every_frames=1,
            )
            begin_stage("decode_detect_track")
            detection_updates = CheckGate(seconds=2, calls=100)

            def progress(frame_index: int, reported: int | None) -> None:
                total = source_record.get("frame_count") or reported
                if total and detection_updates.due(force=frame_index >= total):
                    ratio = min(1.0, frame_index / total)
                    _set_stage(analyses, owner_id, analysis_id, "decode_detect_track", 0.10 + 0.45 * ratio)

            from .live import PreviewPublisher
            adapter_list = list(adapters) if adapters is not None else []
            descriptors = [adapter.descriptor() for adapter in adapter_list]
            policy = DecisionPolicy.load(policy_path or DEFAULT_POLICY_PATH).bind(descriptors)
            preview = PreviewPublisher(run_id, policy, request.zones, publish_preview) if publish_preview else None
            # Restrict refinement to reviewed geometry. The independent preview
            # detector must never change a proposed layout when this is enabled.
            if os.getenv("CROWDGUARD_DENSE_DETECTION") == "1" and hasattr(detector, "enable_dense_detection"):
                detector.enable_dense_detection([zone.points for zone in request.zones])
            adaptive = (os.getenv("CROWDGUARD_ADAPTIVE_SAMPLING") == "1"
                        and hasattr(detector, "enable_adaptive_sampling"))
            if adaptive:
                detector.enable_adaptive_sampling()
            with detector.recording() if hasattr(detector, "recording") else nullcontext():
                processing = process_video(
                    request,
                    detector,
                    progress=progress,
                    is_cancelled=check_control,
                    on_sample=preview,
                )
            if adaptive:
                logging.getLogger(__name__).info("Reused identical detector crops=%d", detector.reused_crops)
            if hasattr(detector, "dense_views"):
                logging.getLogger(__name__).info(
                    "Dense detection run=%s refinement views=%d", run_id, detector.dense_views,
                )
            check_control()

            begin_stage("features")
            windows = processing.windows
            begin_stage("model_adapters")
            producer_list = list(producers)
            # The default forecast is review-only. Explicitly injected pipelines
            # (including an empty list) keep their configured evidence unchanged.
            if adapters is None:
                trend = CountTrendAdapter(processing.interval_frames / processing.meta.fps)
                adapter_list.append(trend)
                descriptors.append(trend.descriptor())
                producer_list.append(ProjectionProducer(trend.descriptor().feature_schema))
            model_runner = Orchestrator(adapter_list, producer_list)
            evidence_by_window = model_runner.run(windows)

            check_control()
            begin_stage("fusion")
            lookback = max((rule.window_count - 1 for rule in policy.rule_definitions), default=0)
            histories = defaultdict(lambda: deque(maxlen=lookback))
            decisions = {}
            for window in windows:
                key = (window.zone_id, window.window.index)
                history = histories[(window.camera_id, window.zone_id)]
                # Even a forecast warm-up reason must stay out of severity decisions.
                policy_inputs = [] if adapters is None else evidence_by_window.get(key, [])
                decisions[key] = policy.assess(window, policy_inputs, history=tuple(history))
                history.append(window)
            capacity = CapacityTracker()
            result_windows = [
                ZoneWindowResult(
                    analysis_id=analysis_id,
                    run_id=run_id,
                    camera_id=window.camera_id,
                    zone_id=window.zone_id,
                    window=window.window,
                    features=FeatureBlock(
                        schema_id=window.feature_schema.id,
                        schema_version=window.feature_schema.version,
                        values=window.values,
                        units=window.feature_schema.units,
                    ),
                    data_quality=window.data_quality,
                    capacity_outlook=capacity.observe(window),
                    rule_signals=decisions[(window.zone_id, window.window.index)].rule_signals,
                    model_evidence=evidence_by_window.get((window.zone_id, window.window.index), []),
                    assessment=decisions[(window.zone_id, window.window.index)].assessment,
                )
                for window in windows
            ]
            source_fields = SourceMetadata.model_fields
            source = SourceMetadata(**{key: value for key, value in source_record.items() if key in source_fields})
            response = ResultsResponse(
                analysis_id=analysis_id,
                run_id=run_id,
                source=source,
                zone_config=ZoneConfigRef(id=zone_config.id, version=zone_config.version, sha256=zone_config.sha256),
                feature_schema=ZONE_WINDOW_FEATURES_V2,
                models=descriptors,
                policy=PolicyInfo(
                    id=policy.ref.id,
                    version=policy.ref.version,
                    assessment_status=policy.assessment_status,
                    sha256=policy.sha256,
                ),
                windows=result_windows,
            )

            result_path = work / ArtifactName.RESULTS_JSON.value
            feature_path = work / ArtifactName.FEATURES_CSV.value
            _write_features_csv(feature_path, response)
            risk_path = work / ArtifactName.ZONE_RISK_CSV.value
            _write_risk_csv(risk_path, response)

            begin_stage("render")
            overlay = build_overlay_manifest(
                analysis_id,
                run_id,
                fps=processing.meta.fps,
                frame_count=processing.meta.frames_processed,
                interval_frames=processing.interval_frames,
                window_count=processing.window_count,
                zone_order=processing.zone_order,
                assessments=decisions,
                banner_status=policy.assessment_status,
                four_tiers=any(rule.thresholds and "CRITICAL" in rule.thresholds for rule in policy.rule_definitions),
            )
            overlay_path = work / ArtifactName.OVERLAY_MANIFEST.value
            overlay_path.write_text(overlay.model_dump_json(indent=2) + "\n", encoding="utf-8")

            begin_stage("encode")
            video_path = work / ArtifactName.ANNOTATED_VIDEO.value
            archive_path = work / ArtifactName.INCIDENT_CLIPS.value
            clips = plan_clips(response, overlay)
            with incident_archive(archive_path, clips, response, overlay.fps) as record_frame:
                _encode_overlay(
                    source_path,
                    video_path,
                    processing,
                    overlay,
                    record_frame=record_frame,
                    check_control=check_control,
                    progress=lambda done, total: _set_stage(
                        analyses, owner_id, analysis_id, "encode", 0.78 + 0.15 * done / total
                    ),
                )
            response.incident_clip_count = len(clips)
            result_path.write_text(response.model_dump_json(indent=2) + "\n", encoding="utf-8")
            output_files = [
                (ArtifactName.RESULTS_JSON.value, result_path),
                (ArtifactName.FEATURES_CSV.value, feature_path),
                (ArtifactName.ZONE_RISK_CSV.value, risk_path),
                (ArtifactName.OVERLAY_MANIFEST.value, overlay_path),
                (ArtifactName.ANNOTATED_VIDEO.value, video_path),
            ]
            if clips:
                output_files.append((ArtifactName.INCIDENT_CLIPS.value, archive_path))
            manifest_inputs = [
                artifact_metadata(name, path, ARTIFACT_CONTENT_TYPES[ArtifactName(name)])
                for name, path in output_files
            ]
            manifest_path = work / ArtifactName.MANIFEST.value
            monitor.check(work)
            manifest = write_manifest(
                manifest_path,
                analysis_id=analysis_id,
                run_id=run_id,
                artifacts=manifest_inputs,
                schema_versions={
                    "results": response.schema_version,
                    "features": response.feature_schema.ref,
                    "overlay": overlay.schema_version,
                    "policy": policy.ref.id + "@" + policy.ref.version,
                    "models": [descriptor.ref for descriptor in descriptors],
                    **({"detector": detector.version} if hasattr(detector, "version") else {}),
                },
            )

            begin_stage("upload_outputs")
            output_files.append((ArtifactName.MANIFEST.value, manifest_path))
            registered = []
            try:
                for name, path in output_files:
                    check_control()
                    content_type = ARTIFACT_CONTENT_TYPES[ArtifactName(name)]
                    object_key = prefix + name
                    object_store.put_file(object_key, path, content_type=content_type)
                    metadata = artifact_metadata(name, path, content_type)
                    registered.append({
                        **metadata,
                        "object_key": object_key,
                    })
                    monitor.check(work)
            except ProcessingCancelled:
                raise
            except Exception as exc:
                raise AnalysisFailure(ErrorCode.OUTPUT_UPLOAD_FAILED, "Analysis outputs could not be uploaded") from exc

            begin_stage("register")
            if not artifacts.register_run(
                owner_id=owner_id,
                analysis_id=analysis_id,
                run_id=run_id,
                artifacts=registered,
                expected_analysis_status=AnalysisStatus.PROCESSING.value,
            ):
                raise AnalysisFailure(ErrorCode.INVALID_STATE, "Analysis changed before results could be published")

            return AnalysisRunResult(
                analysis_id=analysis_id,
                run_id=run_id,
                results=response,
                overlay_manifest=overlay,
                manifest=manifest,
            )
    except ProcessingCancelled as exc:
        object_store.delete_prefix(prefix)
        _set_terminal(analyses, owner_id, analysis_id, AnalysisStatus.CANCELLED)
        raise AnalysisCancelled("analysis was cancelled") from exc
    except AnalysisFailure as exc:
        object_store.delete_prefix(prefix)
        _fail_analysis(analyses, owner_id, analysis_id, exc.code)
        raise
    except PolicyError as exc:
        object_store.delete_prefix(prefix)
        _fail_analysis(analyses, owner_id, analysis_id, exc.code)
        raise AnalysisFailure(exc.code, "Risk policy could not be loaded") from exc
    except Exception as exc:
        object_store.delete_prefix(prefix)
        _fail_analysis(analyses, owner_id, analysis_id, ErrorCode.PROCESSING_FAILED)
        raise AnalysisFailure(ErrorCode.PROCESSING_FAILED, "Video analysis failed") from exc


def _set_stage(analyses, owner_id: str, analysis_id: str, stage: str, progress: float | None = None) -> None:
    analyses.transition(
        owner_id=owner_id,
        analysis_id=analysis_id,
        expected_status=AnalysisStatus.PROCESSING,
        new_status=AnalysisStatus.PROCESSING,
        stage=stage,
        progress=_STAGE_PROGRESS[stage] if progress is None else max(0.0, min(0.99, progress)),
    )


def _is_cancelled(analyses, owner_id: str, analysis_id: str, callback: Callable[[], bool] | None) -> bool:
    record = analyses.get(owner_id=owner_id, analysis_id=analysis_id)
    return bool(
        record is None
        or record["status"] == AnalysisStatus.CANCELLED.value
        or (callback is not None and callback())
    )


def _check_cancelled(analyses, owner_id: str, analysis_id: str, callback: Callable[[], bool] | None) -> None:
    if _is_cancelled(analyses, owner_id, analysis_id, callback):
        raise ProcessingCancelled("analysis cancelled")


def _fail_analysis(analyses, owner_id: str, analysis_id: str, code: ErrorCode) -> None:
    analyses.transition(
        owner_id=owner_id,
        analysis_id=analysis_id,
        expected_status=AnalysisStatus.PROCESSING,
        new_status=AnalysisStatus.FAILED,
        stage="failed",
        error={"code": code.value, "message": "Video analysis failed"},
    )


def _set_terminal(analyses, owner_id: str, analysis_id: str, status: AnalysisStatus) -> None:
    analyses.transition(
        owner_id=owner_id,
        analysis_id=analysis_id,
        expected_status=AnalysisStatus.PROCESSING,
        new_status=status,
        stage="cancelled",
    )


def _write_features_csv(path: Path, response: ResultsResponse) -> None:
    keys = ["analysis_id", "run_id", "camera_id", "zone_id", "window_index", "window_start_s", "window_end_s"]
    columns = keys + response.feature_schema.columns
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for item in response.windows:
            row = {
                "analysis_id": item.analysis_id,
                "run_id": item.run_id,
                "camera_id": item.camera_id,
                "zone_id": item.zone_id,
                "window_index": item.window.index,
                "window_start_s": item.window.start_s,
                "window_end_s": item.window.end_s,
                **item.features.values,
            }
            writer.writerow(row)


def _write_risk_csv(path: Path, response: ResultsResponse) -> None:
    keys = [
        "analysis_id", "run_id", "camera_id", "zone_id", "window_index", "window_start_s", "window_end_s",
        "level", "assessment_status", "reason_codes", "policy_id", "policy_version", "quality_state",
    ]
    model_columns = []
    for descriptor in response.models:
        prefix = f"model_{descriptor.model_id}@{descriptor.model_version}"
        model_columns.extend([f"{prefix}_status", f"{prefix}_label_space", f"{prefix}_probabilities_json"])
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=keys + model_columns, extrasaction="ignore")
        writer.writeheader()
        for item in response.windows:
            row = {
                "analysis_id": item.analysis_id,
                "run_id": item.run_id,
                "camera_id": item.camera_id,
                "zone_id": item.zone_id,
                "window_index": item.window.index,
                "window_start_s": item.window.start_s,
                "window_end_s": item.window.end_s,
                "level": item.assessment.level.value,
                "assessment_status": item.assessment.assessment_status.value,
                "reason_codes": json.dumps([value.value for value in item.assessment.reason_codes], separators=(",", ":")),
                "policy_id": item.assessment.policy.id,
                "policy_version": item.assessment.policy.version,
                "quality_state": item.data_quality.state.value,
            }
            evidence_by_ref = {f"{value.model_id}@{value.model_version}": value for value in item.model_evidence}
            for descriptor in response.models:
                prefix = f"model_{descriptor.model_id}@{descriptor.model_version}"
                evidence = evidence_by_ref.get(descriptor.ref)
                row[f"{prefix}_status"] = evidence.inference_status.value if evidence else "MISSING"
                row[f"{prefix}_label_space"] = evidence.label_space if evidence else descriptor.label_space
                row[f"{prefix}_probabilities_json"] = (
                    json.dumps(evidence.probabilities, sort_keys=True, separators=(",", ":"))
                    if evidence and evidence.probabilities is not None else ""
                )
            writer.writerow(row)


def _encode_overlay(source_path: Path, output_path: Path, processing, manifest, *,
                    check_control: Callable[[], bool], progress=None, record_frame=None) -> None:
    capture = cv2.VideoCapture(str(source_path))
    if not capture.isOpened():
        capture.release()
        raise AnalysisFailure(ErrorCode.ENCODE_FAILED, "Processed source could not be reopened for rendering")
    encoder = None
    try:
        renderer = OverlayRenderer(
            manifest, processing.polygons,
            measurements={(w.zone_id, w.window.index): w.values for w in processing.windows},
        )
        encoder = imageio_ffmpeg.write_frames(
            str(output_path),
            (processing.meta.width, processing.meta.height),
            pix_fmt_in="bgr24",
            pix_fmt_out="yuv420p",
            fps=processing.meta.fps,
            quality=5,
            codec="libx264",
            output_params=["-preset", "veryfast", "-movflags", "+faststart"],
            macro_block_size=2,
        )
        encoder.send(None)
        updates = CheckGate(seconds=2, calls=100)
        total = processing.meta.frames_processed
        for frame_index in range(total):
            check_control()
            ok, frame = capture.read()
            if not ok or frame is None:
                raise AnalysisFailure(ErrorCode.ENCODE_FAILED, "Source ended before all processed frames could be rendered")
            if frame.shape[1] != processing.meta.width or frame.shape[0] != processing.meta.height:
                frame = cv2.resize(frame, (processing.meta.width, processing.meta.height), interpolation=cv2.INTER_LINEAR)
            tracks = processing.frame_tracks[frame_index] if frame_index < len(processing.frame_tracks) else ()
            rendered = renderer.render(frame, frame_index=frame_index, tracks=tracks)
            rendered = np.ascontiguousarray(rendered)
            encoder.send(rendered)
            if record_frame is not None:
                record_frame(frame_index, rendered)
            if progress is not None and updates.due(force=frame_index + 1 == total):
                progress(frame_index + 1, total)
        encoder.close()
        encoder = None
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise AnalysisFailure(ErrorCode.ENCODE_FAILED, "H.264 encoder produced no output")
    except ProcessingCancelled:
        raise
    except AnalysisFailure:
        raise
    except Exception as exc:
        raise AnalysisFailure(ErrorCode.ENCODE_FAILED, "Annotated H.264 video could not be encoded") from exc
    finally:
        capture.release()
        if encoder is not None:
            try:
                encoder.close()
            except Exception:
                pass
