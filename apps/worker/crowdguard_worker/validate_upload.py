"""Validate a completed upload and publish its preview before it can be started."""

from __future__ import annotations

import hashlib
import base64
import hmac
import logging
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2

from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_contracts.errors import ErrorCode
from crowdguard_contracts.upload import UploadSessionState
from crowdguard_platform.storage.object_store import ObjectStore

from .probe import MediaProbeError, ProbeResult, ProbeSettings, probe_video

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ValidationResult:
    accepted: bool
    analysis_id: str
    error_code: str | None = None
    probe: ProbeResult | None = None


def run_validate_upload(
    *,
    owner_id: str,
    upload_id: str,
    sessions,
    analyses,
    object_store: ObjectStore,
    temp_root: str | Path,
    probe_settings: ProbeSettings | None = None,
    scene_detector_factory: Callable[[], object] | None = None,
) -> ValidationResult:
    """Download, checksum, decode and probe the source; reject and delete on failure."""

    session = sessions.get(owner_id=owner_id, upload_id=upload_id)
    if session is None:
        raise ValueError("upload session was not found")
    if session["state"] != UploadSessionState.UPLOADED.value:
        raise ValueError("upload session is not complete")
    analysis = analyses.get(owner_id=owner_id, analysis_id=session["analysis_id"])
    if analysis is None or analysis["status"] != AnalysisStatus.VALIDATING.value:
        raise ValueError("analysis is not awaiting upload validation")

    root = Path(temp_root)
    root.mkdir(parents=True, exist_ok=True)

    def set_stage(stage: str, progress: float) -> None:
        analyses.transition(
            owner_id=owner_id, analysis_id=session["analysis_id"],
            expected_status=AnalysisStatus.VALIDATING,
            new_status=AnalysisStatus.VALIDATING, stage=stage, progress=progress,
        )

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"validate-{upload_id}-", dir=root) as temp_dir:
        local_source = Path(temp_dir) / "source-video"
        set_stage("download", 0.05)
        object_store.get_to_file(session["object_key"], local_source)
        downloaded = time.monotonic()
        source_info = analysis["source"] or {}
        expected_size = int(source_info.get("size_bytes", 0))
        if local_source.stat().st_size != expected_size:
            return _reject(
                owner_id=owner_id,
                session=session,
                sessions=sessions,
                analyses=analyses,
                object_store=object_store,
                code=ErrorCode.UPLOAD_SIZE_MISMATCH.value,
            )

        set_stage("checksum", 0.35)
        expected_sha = session.get("expected_source_sha256")
        if expected_sha:
            digest = hashlib.sha256()
            with local_source.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(block)
            actual_sha = base64.b64encode(digest.digest()).decode("ascii")
            if not hmac.compare_digest(actual_sha, expected_sha):
                return _reject(
                    owner_id=owner_id,
                    session=session,
                    sessions=sessions,
                    analyses=analyses,
                    object_store=object_store,
                    code=ErrorCode.UPLOAD_REJECTED_CORRUPT.value,
                )

        checksummed = time.monotonic()
        samples = []
        try:
            # Refresh updated_at during long scans. The duration cap is not a
            # reliable total, so do not present it as percent completion.
            probe = probe_video(
                local_source, probe_settings,
                scene_samples=samples,
                progress=lambda done, limit: set_stage("probe", 0.5),
            )
        except MediaProbeError as exc:
            return _reject(
                owner_id=owner_id,
                session=session,
                sessions=sessions,
                analyses=analyses,
                object_store=object_store,
                code=exc.code,
            )

        probed = time.monotonic()
        set_stage("preview", 0.9)
        success, preview_jpeg = cv2.imencode(".jpg", probe.preview_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not success:
            return _reject(
                owner_id=owner_id,
                session=session,
                sessions=sessions,
                analyses=analyses,
                object_store=object_store,
                code=ErrorCode.UPLOAD_REJECTED_CORRUPT.value,
            )
        preview_path = Path(temp_dir) / "preview.jpg"
        preview_path.write_bytes(preview_jpeg.tobytes())
        preview_key = f"analyses/{session['analysis_id']}/preview.jpg"
        object_store.put_file(preview_key, preview_path, content_type="image/jpeg")

        updated_source = {
            **source_info,
            "duration_s": probe.duration_s,
            "fps": probe.fps,
            "width": probe.width,
            "height": probe.height,
            "codec": probe.codec,
            "frame_count": probe.frame_count,
            "fps_fallback_used": probe.fps_fallback_used,
        }
        try:
            from crowdguard.camera_quality import assess_camera

            quality = assess_camera(samples, width=probe.width, height=probe.height)
            updated_source["camera_quality"] = quality.model_dump(mode="json")
        except Exception as exc:
            # Diagnostics are advisory. Do not reject decodable media or silently
            # claim a usable view when the optional check itself failed.
            logger.warning("Camera check unavailable (analysis_id=%s, reason=%s)",
                           session["analysis_id"], type(exc).__name__)
            updated_source["camera_quality"] = {
                "sampled_frames": 0, "width": probe.width, "height": probe.height,
                "flags": ["unavailable"], "fingerprint": None,
            }
        if scene_detector_factory and samples:
            # Optional setup help must not reject a valid upload or reuse tracking state.
            try:
                from crowdguard.zone_agent import propose_zones

                proposals = propose_zones(samples, scene_detector_factory)
                updated_source["zone_suggestions"] = proposals.model_dump(mode="json", exclude_none=True)
            except Exception as exc:
                logger.warning("Zone suggestions unavailable (analysis_id=%s, reason=%s)",
                               session["analysis_id"], type(exc).__name__)
        if not analyses.transition(
            owner_id=owner_id,
            analysis_id=session["analysis_id"],
            expected_status=AnalysisStatus.VALIDATING,
            new_status=AnalysisStatus.READY,
            progress=1.0,
            source=updated_source,
        ):
            object_store.delete_object(preview_key)
            raise RuntimeError("analysis state changed while validation was running")
        logger.info(
            "Upload validation complete (analysis_id=%s download_s=%.2f checksum_s=%.2f probe_s=%.2f preview_s=%.2f frames=%d)",
            session["analysis_id"], downloaded - started, checksummed - downloaded,
            probed - checksummed, time.monotonic() - probed, probe.frame_count,
        )
        return ValidationResult(accepted=True, analysis_id=session["analysis_id"], probe=probe)


def _reject(*, owner_id, session, sessions, analyses, object_store, code: str) -> ValidationResult:
    object_store.delete_object(session["object_key"])
    object_store.delete_object(f"analyses/{session['analysis_id']}/preview.jpg")
    sessions.transition(
        owner_id=owner_id,
        upload_id=session["upload_id"],
        expected_state=UploadSessionState.UPLOADED,
        new_state=UploadSessionState.FAILED,
    )
    analyses.transition(
        owner_id=owner_id,
        analysis_id=session["analysis_id"],
        expected_status=AnalysisStatus.VALIDATING,
        new_status=AnalysisStatus.FAILED,
        error={"code": code},
    )
    return ValidationResult(accepted=False, analysis_id=session["analysis_id"], error_code=code)
