"""Owner-scoped analysis lifecycle, results, and artifact access."""

from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from crowdguard_contracts.analysis import (
    AnalysisStage,
    AnalysisStatus,
    AnalysisStatusResponse,
    SourceMetadata,
    StartAnalysisRequest,
    ZoneConfigRef,
)
from crowdguard_contracts.errors import ApiError, ErrorCode
from crowdguard_contracts.results import ArtifactLink, ArtifactName, IncidentReview, IncidentReviewUpdate, ResultsResponse
from crowdguard_platform.storage.object_store import ObjectStore


class AnalysisServiceError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, status_code: int):
        super().__init__(message)
        self.error = ApiError(code=code, message=message)
        self.status_code = status_code


class AnalysisService:
    def __init__(self, *, analyses, zones, jobs, artifacts, audit, object_store: ObjectStore):
        self.analyses = analyses
        self.zones = zones
        self.jobs = jobs
        self.artifacts = artifacts
        self.audit = audit
        self.object_store = object_store
        self._incident_lock = Lock()
        self._incident_index: OrderedDict[tuple, tuple[tuple[str, int], ...]] = OrderedDict()

    def status(self, *, owner_id: str, analysis_id: str) -> AnalysisStatusResponse:
        record = self._owned(owner_id, analysis_id)
        return self._status_response(record)

    def list(
        self,
        *,
        owner_id: str,
        status: AnalysisStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AnalysisStatusResponse]:
        records = self.analyses.list_for_owner(
            owner_id=owner_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return [self._status_response(record) for record in records]

    def start(self, *, owner_id: str, analysis_id: str, request: StartAnalysisRequest) -> AnalysisStatusResponse:
        record = self._owned(owner_id, analysis_id)
        if record["status"] in {AnalysisStatus.QUEUED.value, AnalysisStatus.PROCESSING.value}:
            if record.get("zone_config_id") != request.zone_config_id:
                raise AnalysisServiceError(
                    ErrorCode.INVALID_STATE,
                    "Analysis already started with a different zone configuration",
                    status_code=409,
                )
            return self._status_response(record)
        if record["status"] == AnalysisStatus.COMPLETED.value:
            return self._status_response(record)
        if record["status"] != AnalysisStatus.READY.value:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis must be ready before it can start", status_code=409)
        zone = self.zones.get(owner_id=owner_id, config_id=request.zone_config_id)
        if zone is None:
            raise AnalysisServiceError(ErrorCode.ZONE_CONFIG_INVALID, "Zone configuration was not found", status_code=422)
        self.analyses.queue(
            owner_id=owner_id,
            analysis_id=analysis_id,
            zone_config_id=zone.id,
            zone_config_version=zone.version,
            job_id=f"job_{uuid.uuid4().hex}",
        )
        current = self._owned(owner_id, analysis_id)
        if current["status"] == AnalysisStatus.QUEUED.value:
            return self._status_response(current)
        if current["status"] == AnalysisStatus.CANCELLED.value:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis was cancelled before it could start", status_code=409)
        raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis state changed before it could start", status_code=409)

    def cancel(self, *, owner_id: str, analysis_id: str) -> AnalysisStatusResponse:
        record = self._owned(owner_id, analysis_id)
        if record["status"] == AnalysisStatus.CANCELLED.value:
            return self._status_response(record)
        if record["status"] in {AnalysisStatus.COMPLETED.value, AnalysisStatus.FAILED.value}:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "A completed analysis cannot be cancelled", status_code=409)
        if record["status"] in {AnalysisStatus.AWAITING_UPLOAD.value, AnalysisStatus.VALIDATING.value}:
            raise AnalysisServiceError(
                ErrorCode.INVALID_STATE,
                "Abort the upload before validation, or wait for validation to finish",
                status_code=409,
            )
        if not self.analyses.cancel(owner_id=owner_id, analysis_id=analysis_id):
            current = self._owned(owner_id, analysis_id)
            if current["status"] != AnalysisStatus.CANCELLED.value:
                raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis state changed before cancellation", status_code=409)
            record = current
        else:
            record = self._owned(owner_id, analysis_id)
        return self._status_response(record)

    def results(self, *, owner_id: str, analysis_id: str, limit: int = 100, cursor: str | None = None) -> ResultsResponse:
        record = self._owned(owner_id, analysis_id)
        if not 1 <= limit <= 500:
            raise AnalysisServiceError(ErrorCode.VALIDATION_ERROR, "limit must be between 1 and 500", status_code=422)
        run_id = record.get("result_run_id")
        if record["status"] != AnalysisStatus.COMPLETED.value or not run_id:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis results are not ready", status_code=409)
        artifact = self._registered_artifact(owner_id, analysis_id, run_id, ArtifactName.RESULTS_JSON.value)
        offset = self._decode_cursor(cursor, run_id) if cursor else 0
        response = self._read_results(analysis_id, run_id, artifact)
        if offset > len(response.windows):
            raise AnalysisServiceError(ErrorCode.VALIDATION_ERROR, "Results cursor is out of range", status_code=400)
        if not offset:
            self._remember_incidents(owner_id, response, artifact["sha256"])
        page = response.windows[offset:offset + limit]
        next_offset = offset + len(page)
        next_cursor = self._encode_cursor(run_id, next_offset) if next_offset < len(response.windows) else None
        return response.model_copy(update={"windows": page, "next_cursor": next_cursor})

    def _read_results(self, analysis_id: str, run_id: str, artifact: dict) -> ResultsResponse:
        with tempfile.TemporaryDirectory(prefix="crowdguard-results-") as temp_dir:
            local = Path(temp_dir) / "results.json"
            try:
                self.object_store.get_to_file(artifact["object_key"], local)
                if local.stat().st_size != artifact["size_bytes"]:
                    raise ValueError("result artifact size does not match its registration")
                result_bytes = local.read_bytes()
                if hashlib.sha256(result_bytes).hexdigest() != artifact["sha256"]:
                    raise ValueError("result artifact checksum does not match its registration")
                response = ResultsResponse.model_validate_json(result_bytes)
            except Exception as exc:
                raise AnalysisServiceError(ErrorCode.PROCESSING_FAILED, "Registered results could not be read", status_code=503) from exc
        if response.analysis_id != analysis_id or response.run_id != run_id:
            raise AnalysisServiceError(ErrorCode.PROCESSING_FAILED, "Registered results do not match the active run", status_code=503)
        return response

    def _remember_incidents(self, owner_id: str, results: ResultsResponse, digest: str):
        key = (owner_id, results.analysis_id, results.run_id, digest)
        incidents = tuple((row.zone_id, row.window.index) for row in results.escalations())
        with self._incident_lock:
            self._incident_index[key] = incidents
            self._incident_index.move_to_end(key)
            if len(self._incident_index) > 8:
                self._incident_index.popitem(last=False)
        return incidents

    def _incident_keys(self, owner_id: str, analysis_id: str):
        record = self._owned(owner_id, analysis_id)
        run_id = record.get("result_run_id")
        if record["status"] != AnalysisStatus.COMPLETED.value or not run_id:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis results are not ready", status_code=409)
        artifact = self._registered_artifact(owner_id, analysis_id, run_id, ArtifactName.RESULTS_JSON.value)
        key = (owner_id, analysis_id, run_id, artifact["sha256"])
        with self._incident_lock:
            incidents = self._incident_index.get(key)
        if incidents is None:
            results = self._read_results(analysis_id, run_id, artifact)
            incidents = self._remember_incidents(owner_id, results, artifact["sha256"])
        return run_id, incidents

    def incident_reviews(self, *, owner_id: str, analysis_id: str) -> list[IncidentReview]:
        run_id, incidents = self._incident_keys(owner_id, analysis_id)
        saved = self.analyses.incident_reviews(owner_id=owner_id, analysis_id=analysis_id, run_id=run_id)
        by_key = {(row["zone_id"], row["window_index"]): IncidentReview(**row) for row in saved}
        return [
            by_key.get((zone, index)) or IncidentReview(
                run_id=run_id, zone_id=zone, window_index=index, revision=0, status="open", note=""
            )
            for zone, index in incidents
        ]

    def save_incident_review(self, *, owner_id: str, analysis_id: str, update: IncidentReviewUpdate) -> IncidentReview:
        run_id, incidents = self._incident_keys(owner_id, analysis_id)
        if update.run_id != run_id or (update.zone_id, update.window_index) not in incidents:
            raise AnalysisServiceError(ErrorCode.NOT_FOUND, "Incident was not found", status_code=404)
        saved = self.analyses.save_incident_review(owner_id=owner_id, analysis_id=analysis_id, update=update)
        if saved is None:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Review changed. Reload before editing.", status_code=409)
        return IncidentReview(**saved)

    def artifact(self, *, owner_id: str, analysis_id: str, name: str) -> ArtifactLink:
        record = self._owned(owner_id, analysis_id)
        try:
            artifact_name = ArtifactName(name)
        except ValueError as exc:
            raise AnalysisServiceError(ErrorCode.NOT_FOUND, "Artifact was not found", status_code=404) from exc
        run_id = record.get("result_run_id")
        if record["status"] != AnalysisStatus.COMPLETED.value or not run_id:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis artifacts are not ready", status_code=409)
        artifact = self._registered_artifact(owner_id, analysis_id, run_id, artifact_name.value)
        try:
            presigned = self.object_store.presign_get(artifact["object_key"], expires_in=300)
        except Exception as exc:
            raise AnalysisServiceError(ErrorCode.PROCESSING_FAILED, "Artifact download is temporarily unavailable", status_code=503) from exc
        self.audit.append(
            owner_id=owner_id,
            event_type="artifact.download_url_issued",
            actor_id=owner_id,
            target_type="artifact",
            target_id=artifact["artifact_id"],
            details={"analysis_id": analysis_id, "run_id": run_id, "name": artifact_name.value},
        )
        return ArtifactLink(
            name=artifact_name,
            url=str(presigned["url"]),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=300),
        )

    def preview(self, *, owner_id: str, analysis_id: str) -> dict[str, Any]:
        record = self._owned(owner_id, analysis_id)
        if record["status"] in {AnalysisStatus.AWAITING_UPLOAD.value, AnalysisStatus.VALIDATING.value}:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Preview is not ready", status_code=409)
        key = f"analyses/{analysis_id}/preview.jpg"
        try:
            self.object_store.head(key)
            presigned = self.object_store.presign_get(key, expires_in=300)
        except Exception as exc:
            raise AnalysisServiceError(ErrorCode.NOT_FOUND, "Preview was not found", status_code=404) from exc
        self.audit.append(
            owner_id=owner_id,
            event_type="artifact.download_url_issued",
            actor_id=owner_id,
            target_type="analysis_preview",
            target_id=analysis_id,
            details={"analysis_id": analysis_id, "name": "preview.jpg"},
        )
        return {
            "analysis_id": analysis_id,
            "url": str(presigned["url"]),
            "expires_at": datetime.now(timezone.utc) + timedelta(seconds=300),
            "zone_suggestions": (record.get("source") or {}).get("zone_suggestions"),
            "camera_quality": (record.get("source") or {}).get("camera_quality"),
        }

    def delete(self, *, owner_id: str, analysis_id: str) -> None:
        record = self._owned(owner_id, analysis_id)
        if record["status"] not in {
            AnalysisStatus.COMPLETED.value,
            AnalysisStatus.FAILED.value,
            AnalysisStatus.CANCELLED.value,
        }:
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Cancel the active analysis before deleting it", status_code=409)
        try:
            self.object_store.delete_prefix(f"uploads/{analysis_id}/")
            self.object_store.delete_prefix(f"analyses/{analysis_id}/")
        except Exception as exc:
            raise AnalysisServiceError(ErrorCode.PROCESSING_FAILED, "Analysis data could not be deleted", status_code=503) from exc
        if not self.analyses.delete_with_audit(owner_id=owner_id, analysis_id=analysis_id, actor_id=owner_id):
            raise AnalysisServiceError(ErrorCode.INVALID_STATE, "Analysis changed before it could be deleted", status_code=409)
        with self._incident_lock:
            for key in list(self._incident_index):
                if key[:2] == (owner_id, analysis_id):
                    del self._incident_index[key]

    def _owned(self, owner_id: str, analysis_id: str) -> dict[str, Any]:
        record = self.analyses.get(owner_id=owner_id, analysis_id=analysis_id)
        if record is None:
            raise AnalysisServiceError(ErrorCode.NOT_FOUND, "Analysis was not found", status_code=404)
        return record

    def _registered_artifact(self, owner_id: str, analysis_id: str, run_id: str, name: str) -> dict[str, Any]:
        artifact = next(
            (item for item in self.artifacts.list_for_analysis(owner_id=owner_id, analysis_id=analysis_id, run_id=run_id)
             if item["name"] == name),
            None,
        )
        if artifact is None:
            raise AnalysisServiceError(ErrorCode.NOT_FOUND, "Artifact was not found", status_code=404)
        return artifact

    def _status_response(self, record: dict[str, Any]) -> AnalysisStatusResponse:
        source = record.get("source") or None
        if source:
            allowed = SourceMetadata.model_fields
            source = SourceMetadata(**{key: value for key, value in source.items() if key in allowed})
        zone_ref = None
        if record.get("zone_config_id") and record.get("zone_config_version"):
            zone = self.zones.get(
                owner_id=record["owner_id"],
                config_id=record["zone_config_id"],
                version=record["zone_config_version"],
            )
            if zone is not None:
                zone_ref = ZoneConfigRef(id=zone.id, version=zone.version, sha256=zone.sha256)
        raw_error = record.get("error")
        error = None
        if raw_error:
            try:
                error = {"code": ErrorCode(raw_error.get("code", "PROCESSING_FAILED")),
                         "message": raw_error.get("message", "Analysis failed")}
            except ValueError:
                error = {"code": ErrorCode.PROCESSING_FAILED, "message": "Analysis failed"}
        return AnalysisStatusResponse(
            analysis_id=record["analysis_id"],
            status=AnalysisStatus(record["status"]),
            stage=AnalysisStage(record["stage"]) if record.get("stage") in {item.value for item in AnalysisStage} else None,
            progress=record["progress"],
            created_at=record["created_at"],
            updated_at=record["updated_at"],
            source=source,
            zone_config=zone_ref,
            error=error,
        )

    def _encode_cursor(self, run_id: str, offset: int) -> str:
        raw = json.dumps({"run_id": run_id, "offset": offset}, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def _decode_cursor(self, cursor: str, run_id: str) -> int:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            payload = json.loads(raw)
            offset = payload["offset"]
            if payload["run_id"] != run_id or not isinstance(offset, int) or offset < 0:
                raise ValueError
            return offset
        except Exception as exc:
            raise AnalysisServiceError(ErrorCode.VALIDATION_ERROR, "Results cursor is invalid", status_code=400) from exc
