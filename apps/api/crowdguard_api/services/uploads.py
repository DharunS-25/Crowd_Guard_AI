"""Upload-session orchestration over contracts, repositories, and object storage."""

from __future__ import annotations

import math
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from botocore.exceptions import ClientError
from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_contracts.errors import ApiError, ErrorCode
from crowdguard_contracts.upload import (
    CompleteUploadRequest,
    CompleteUploadResponse,
    CreateUploadRequest,
    CreateUploadResponse,
    PartUrl,
    PartUrlsRequest,
    PartUrlsResponse,
    UploadSessionResponse,
    UploadSessionState,
    UploadStrategy,
    UploadedPart,
)

from crowdguard_platform.repositories import (
    AnalysisRepository,
    AuditRepository,
    UploadSessionRepository,
)
from crowdguard_platform.storage.object_store import ObjectStore


MIB = 1024 * 1024


@dataclass(frozen=True)
class UploadConfig:
    max_bytes: int = 2 * 1024 * 1024 * 1024
    max_duration_s: int = 600
    max_width: int = 3840
    max_height: int = 2160
    allowed_content_types: frozenset[str] = field(
        default_factory=lambda: frozenset({"video/mp4", "video/quicktime", "video/x-msvideo"})
    )
    multipart_threshold_bytes: int = 100 * MIB
    part_size_bytes: int = 16 * MIB
    max_concurrency: int = 3
    part_url_ttl_s: int = 900
    session_ttl_s: int = 24 * 60 * 60
    max_active_uploads: int = 3
    max_active_analyses: int = 5
    max_create_per_minute: int = 20
    max_parts: int = 10_000
    defer_missing_single_put_checksum_to_worker: bool = False

    def __post_init__(self) -> None:
        if self.max_bytes <= 0 or self.multipart_threshold_bytes <= 0:
            raise ValueError("upload byte limits must be positive")
        if self.part_size_bytes < 5 * MIB or self.part_size_bytes > 5 * 1024 * MIB:
            raise ValueError("S3 multipart part size must be between 5 MiB and 5 GiB")
        if not 1 <= self.max_concurrency <= 50 or self.max_parts > 10_000:
            raise ValueError("upload concurrency or part count limit is invalid")
        if min(self.part_url_ttl_s, self.session_ttl_s, self.max_active_uploads,
               self.max_active_analyses, self.max_create_per_minute) < 1:
            raise ValueError("upload TTLs and quotas must be positive")

    @classmethod
    def from_env(cls) -> "UploadConfig":
        return cls(
            max_bytes=int(os.getenv("UPLOAD_MAX_BYTES", str(2 * 1024 * 1024 * 1024))),
            max_duration_s=int(os.getenv("UPLOAD_MAX_DURATION_S", "600")),
            max_width=int(os.getenv("UPLOAD_MAX_WIDTH", "3840")),
            max_height=int(os.getenv("UPLOAD_MAX_HEIGHT", "2160")),
            multipart_threshold_bytes=int(os.getenv("UPLOAD_MULTIPART_THRESHOLD_BYTES", str(100 * MIB))),
            part_size_bytes=int(os.getenv("UPLOAD_PART_SIZE_BYTES", str(16 * MIB))),
            max_concurrency=int(os.getenv("UPLOAD_MAX_CONCURRENT_PARTS", "3")),
            part_url_ttl_s=int(os.getenv("UPLOAD_PART_URL_TTL_S", "900")),
            session_ttl_s=int(os.getenv("UPLOAD_SESSION_TTL_S", str(24 * 60 * 60))),
            max_active_uploads=int(os.getenv("UPLOAD_MAX_ACTIVE_SESSIONS", "3")),
            max_active_analyses=int(os.getenv("UPLOAD_MAX_ACTIVE_ANALYSES", "5")),
            max_create_per_minute=int(os.getenv("UPLOAD_CREATE_RATE_PER_MINUTE", "20")),
            defer_missing_single_put_checksum_to_worker=(
                os.getenv("CROWDGUARD_DEFER_MISSING_SINGLE_PUT_CHECKSUM_TO_WORKER", "false").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
        )


class UploadServiceError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, status_code: int, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.error = ApiError(code=code, message=message, details=details)
        self.status_code = status_code


class UploadService:
    def __init__(
        self,
        *,
        sessions: UploadSessionRepository,
        analyses: AnalysisRepository,
        audit: AuditRepository,
        object_store: ObjectStore,
        config: UploadConfig | None = None,
    ):
        self.sessions = sessions
        self.analyses = analyses
        self.audit = audit
        self.object_store = object_store
        self.config = config or UploadConfig.from_env()

    def create(
        self,
        *,
        owner_id: str,
        request: CreateUploadRequest,
        idempotency_key: str | None = None,
    ) -> CreateUploadResponse:
        now = datetime.now(timezone.utc)
        if idempotency_key:
            existing = self.sessions.get_by_idempotency_key(owner_id=owner_id, idempotency_key=idempotency_key)
            if existing is not None:
                return self._create_response(existing)

        since = now - timedelta(minutes=1)
        if self.audit.count_events_since(
            owner_id=owner_id, event_type="upload.create_attempted", since=since
        ) >= self.config.max_create_per_minute:
            raise UploadServiceError(ErrorCode.RATE_LIMITED, "Upload creation rate limit exceeded", status_code=429)
        self.audit.append(
            owner_id=owner_id, event_type="upload.create_attempted", actor_id=owner_id,
            target_type="owner", target_id=owner_id, details={}, occurred_at=now,
        )

        if request.size_bytes > self.config.max_bytes:
            raise UploadServiceError(ErrorCode.UPLOAD_TOO_LARGE, "Video exceeds the configured upload size limit", status_code=413)
        if request.content_type not in self.config.allowed_content_types:
            raise UploadServiceError(ErrorCode.UPLOAD_TYPE_NOT_ALLOWED, "Video content type is not allowed", status_code=415)
        if self.sessions.count_active(owner_id=owner_id) >= self.config.max_active_uploads:
            raise UploadServiceError(ErrorCode.QUOTA_EXCEEDED, "Too many active upload sessions", status_code=429)
        if self.analyses.count_active(owner_id=owner_id) >= self.config.max_active_analyses:
            raise UploadServiceError(ErrorCode.QUOTA_EXCEEDED, "Too many active analyses", status_code=429)

        strategy = UploadStrategy.MULTIPART if request.size_bytes >= self.config.multipart_threshold_bytes else UploadStrategy.SINGLE
        part_size = self.config.part_size_bytes if strategy is UploadStrategy.MULTIPART else request.size_bytes
        part_count = math.ceil(request.size_bytes / part_size)
        if part_count > self.config.max_parts:
            raise UploadServiceError(ErrorCode.UPLOAD_TOO_MANY_PARTS, "Video requires too many upload parts", status_code=413)

        analysis_id, upload_id = f"an_{uuid.uuid4().hex}", f"up_{uuid.uuid4().hex}"
        object_key = f"uploads/{analysis_id}/source"
        expires_at = now + timedelta(seconds=self.config.session_ttl_s)
        if not self.analyses.create(
            owner_id=owner_id,
            analysis_id=analysis_id,
            status=AnalysisStatus.AWAITING_UPLOAD,
            source={
                "display_name": request.display_name,
                "size_bytes": request.size_bytes,
                "content_type": request.content_type,
            },
            created_at=now,
        ):
            raise UploadServiceError(ErrorCode.UPLOAD_STORAGE_ERROR, "Could not create upload session", status_code=503)

        s3_upload_id = None
        try:
            if strategy is UploadStrategy.MULTIPART:
                s3_upload_id = self.object_store.create_multipart_upload(
                    object_key, content_type=request.content_type, checksum_algorithm="SHA256"
                )
            created = self.sessions.create(
                owner_id=owner_id,
                upload_id=upload_id,
                analysis_id=analysis_id,
                state=UploadSessionState.CREATED,
                strategy=strategy,
                part_size=part_size,
                part_count=part_count,
                expires_at=expires_at,
                object_key=object_key,
                s3_upload_id=s3_upload_id,
                idempotency_key=idempotency_key,
                created_at=now,
            )
            if not created:
                if s3_upload_id:
                    self.object_store.abort_multipart_upload(object_key, s3_upload_id)
                self.analyses.transition(
                    owner_id=owner_id,
                    analysis_id=analysis_id,
                    expected_status=AnalysisStatus.AWAITING_UPLOAD,
                    new_status=AnalysisStatus.FAILED,
                    error={"code": ErrorCode.INVALID_STATE.value},
                )
                raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload request conflicts with an existing request", status_code=409)
        except UploadServiceError:
            raise
        except Exception as exc:
            if s3_upload_id:
                try:
                    self.object_store.abort_multipart_upload(object_key, s3_upload_id)
                except Exception:
                    pass
            self.analyses.transition(
                owner_id=owner_id, analysis_id=analysis_id,
                expected_status=AnalysisStatus.AWAITING_UPLOAD, new_status=AnalysisStatus.FAILED,
                error={"code": ErrorCode.UPLOAD_STORAGE_ERROR.value},
            )
            raise UploadServiceError(ErrorCode.UPLOAD_STORAGE_ERROR, "Upload storage is unavailable", status_code=502) from exc

        self.audit.append(
            owner_id=owner_id, event_type="upload.created", actor_id=owner_id,
            target_type="upload", target_id=upload_id,
            details={
                "analysis_id": analysis_id,
                "strategy": strategy.value,
                "authorization_attested": request.authorization_attested,
            },
            occurred_at=now,
        )
        record = self.sessions.get(owner_id=owner_id, upload_id=upload_id)
        return self._create_response(record)

    def part_urls(self, *, owner_id: str, upload_id: str, request: PartUrlsRequest) -> PartUrlsResponse:
        session = self._get_session(owner_id, upload_id)
        self._check_expiration(session)
        state = UploadSessionState(session["state"])
        if state not in {UploadSessionState.CREATED, UploadSessionState.UPLOADING}:
            raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload session cannot accept part URLs", status_code=409)
        if len({item.part_number for item in request.parts}) != len(request.parts):
            raise UploadServiceError(ErrorCode.UPLOAD_PART_INVALID, "Part numbers must be unique", status_code=400)
        analysis = self.analyses.get(owner_id=owner_id, analysis_id=session["analysis_id"])
        size_bytes = int(analysis["source"]["size_bytes"])
        strategy = UploadStrategy(session["strategy"])
        created_urls = []
        for part in request.parts:
            expected = self._expected_part_size(session, size_bytes, part.part_number)
            if part.size_bytes != expected:
                raise UploadServiceError(
                    ErrorCode.UPLOAD_PART_INVALID, "Part size does not match this upload", status_code=400,
                    details={"part_number": part.part_number},
                )
            if strategy is UploadStrategy.SINGLE:
                signed = self.object_store.presign_put(
                    session["object_key"],
                    content_type=analysis["source"]["content_type"],
                    checksum_sha256=part.checksum_sha256,
                    expires_in=self.config.part_url_ttl_s,
                )
            else:
                signed = self.object_store.presign_upload_part(
                    session["object_key"],
                    session["s3_upload_id"],
                    part_number=part.part_number,
                    checksum_sha256=part.checksum_sha256,
                    expires_in=self.config.part_url_ttl_s,
                )
            created_urls.append(
                PartUrl(
                    part_number=part.part_number,
                    url=signed["url"],
                    expires_at=datetime.now(timezone.utc) + timedelta(seconds=self.config.part_url_ttl_s),
                    required_headers=dict(signed.get("required_headers", {})),
                )
            )
        if state is UploadSessionState.CREATED and not self.sessions.transition(
            owner_id=owner_id, upload_id=upload_id,
            expected_state=UploadSessionState.CREATED, new_state=UploadSessionState.UPLOADING,
        ):
            current = self._get_session(owner_id, upload_id)
            if current["state"] != UploadSessionState.UPLOADING.value:
                raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload session changed while issuing URLs", status_code=409)
        return PartUrlsResponse(parts=created_urls)

    def get(self, *, owner_id: str, upload_id: str) -> UploadSessionResponse:
        session = self._get_session(owner_id, upload_id)
        parts = []
        if session["strategy"] == UploadStrategy.MULTIPART.value and session["state"] in {
            UploadSessionState.CREATED.value,
            UploadSessionState.UPLOADING.value,
            UploadSessionState.COMPLETING.value,
        }:
            try:
                server_parts = self.object_store.list_parts(session["object_key"], session["s3_upload_id"])
            except Exception as exc:
                if not _is_no_such_upload(exc):
                    raise self._storage_error(exc) from exc
                server_parts = []
            for part in server_parts:
                parts.append(
                    UploadedPart(
                        part_number=part["part_number"],
                        size_bytes=part["size_bytes"],
                        etag=part["etag"],
                        checksum_sha256=part.get("checksum_sha256"),
                    )
                )
                if session["state"] in {"created", "uploading"}:
                    self.sessions.record_part(
                        owner_id=owner_id, upload_id=upload_id,
                        part_number=part["part_number"], size_bytes=part["size_bytes"],
                        etag=part["etag"], checksum_sha256=part.get("checksum_sha256"),
                    )
        else:
            parts = [UploadedPart(**part) for part in session["parts"]]
        return UploadSessionResponse(
            upload_id=session["upload_id"],
            analysis_id=session["analysis_id"],
            state=UploadSessionState(session["state"]),
            strategy=UploadStrategy(session["strategy"]),
            part_size=session["part_size"],
            part_count=session["part_count"],
            expires_at=session["expires_at"],
            parts=parts,
        )

    def complete(
        self,
        *,
        owner_id: str,
        upload_id: str,
        request: CompleteUploadRequest,
        idempotency_key: str,
    ) -> CompleteUploadResponse:
        session = self._get_session(owner_id, upload_id)
        if session["state"] == UploadSessionState.UPLOADED.value:
            if session["result"] is not None:
                return CompleteUploadResponse.model_validate(session["result"])
            return CompleteUploadResponse(
                upload_id=upload_id, analysis_id=session["analysis_id"],
                state=UploadSessionState.UPLOADED, analysis_status=AnalysisStatus.VALIDATING,
            )
        self._check_expiration(session)
        state = UploadSessionState(session["state"])
        if state not in {UploadSessionState.UPLOADING, UploadSessionState.COMPLETING}:
            raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload is not ready to complete", status_code=409)
        if state is UploadSessionState.UPLOADING and not self.sessions.transition(
            owner_id=owner_id, upload_id=upload_id,
            expected_state=UploadSessionState.UPLOADING, new_state=UploadSessionState.COMPLETING,
        ):
            session = self._get_session(owner_id, upload_id)
            if session["state"] != UploadSessionState.COMPLETING.value:
                raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload state changed while completing", status_code=409)

        analysis = self.analyses.get(owner_id=owner_id, analysis_id=session["analysis_id"])
        expected_size = int(analysis["source"]["size_bytes"])
        try:
            if session["strategy"] == UploadStrategy.MULTIPART.value:
                try:
                    verified_parts = self._verify_multipart_parts(session, request.parts, expected_size)
                except Exception as exc:
                    if not _is_no_such_upload(exc):
                        raise
                    # A lost response after successful completion is reconciled
                    # below by checking the generated object key and byte count.
                    verified_parts = None
                if verified_parts is not None:
                    try:
                        self.object_store.complete_multipart_upload(
                            session["object_key"], session["s3_upload_id"], verified_parts
                        )
                    except Exception as exc:
                        if not _is_no_such_upload(exc):
                            raise
                self._verify_head(session["object_key"], expected_size, multipart=True)
            else:
                if not request.checksum_sha256:
                    self._restore_uploading(owner_id, upload_id)
                    raise UploadServiceError(
                        ErrorCode.UPLOAD_PART_INVALID, "A whole-file SHA-256 checksum is required", status_code=400
                    )
                head = self.object_store.head(session["object_key"])
                if head["content_length"] != expected_size or head["content_length"] > self.config.max_bytes:
                    self._restore_uploading(owner_id, upload_id)
                    raise UploadServiceError(
                        ErrorCode.UPLOAD_SIZE_MISMATCH, "Uploaded file size does not match the declared size", status_code=400
                    )
                stored_checksum = head.get("checksum_sha256")
                checksum_is_missing_for_emulator = (
                    stored_checksum is None and self.config.defer_missing_single_put_checksum_to_worker
                )
                if stored_checksum != request.checksum_sha256 and not checksum_is_missing_for_emulator:
                    self._restore_uploading(owner_id, upload_id)
                    raise UploadServiceError(
                        ErrorCode.UPLOAD_PART_MISMATCH, "Uploaded file checksum does not match", status_code=400
                    )
        except UploadServiceError:
            self._restore_uploading(owner_id, upload_id)
            raise
        except Exception as exc:
            self._restore_uploading(owner_id, upload_id)
            raise self._storage_error(exc) from exc

        result = CompleteUploadResponse(
            upload_id=upload_id,
            analysis_id=session["analysis_id"],
            state=UploadSessionState.UPLOADED,
            analysis_status=AnalysisStatus.VALIDATING,
        )
        committed = self.sessions.commit_uploaded(
            owner_id=owner_id,
            upload_id=upload_id,
            job_id=f"validate-{session['analysis_id']}",
            expected_source_sha256=request.checksum_sha256,
            result=result.model_dump(mode="json"),
            actor_id=owner_id,
        )
        if not committed:
            current = self._get_session(owner_id, upload_id)
            if current["state"] == UploadSessionState.UPLOADED.value and current["result"]:
                return CompleteUploadResponse.model_validate(current["result"])
            raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload completion could not be committed", status_code=409)
        return result

    def abort(self, *, owner_id: str, upload_id: str) -> None:
        session = self.sessions.get(owner_id=owner_id, upload_id=upload_id)
        if session is None:
            raise self._not_found()
        if session["state"] == UploadSessionState.ABORTED.value:
            return
        if session["state"] == UploadSessionState.UPLOADED.value:
            self.object_store.delete_object(session["object_key"])
        elif session["strategy"] == UploadStrategy.MULTIPART.value:
            self.object_store.abort_multipart_upload(session["object_key"], session["s3_upload_id"])
        if not self.sessions.transition(
            owner_id=owner_id, upload_id=upload_id,
            expected_state=UploadSessionState(session["state"]), new_state=UploadSessionState.ABORTED,
        ):
            current = self._get_session(owner_id, upload_id)
            if current["state"] != UploadSessionState.ABORTED.value:
                raise UploadServiceError(ErrorCode.INVALID_STATE, "Upload state changed while aborting", status_code=409)
        self.analyses.transition(
            owner_id=owner_id, analysis_id=session["analysis_id"],
            expected_status=AnalysisStatus.AWAITING_UPLOAD,
            new_status=AnalysisStatus.CANCELLED,
        )
        self.audit.append(
            owner_id=owner_id, event_type="upload.aborted", actor_id=owner_id,
            target_type="upload", target_id=upload_id, details={"analysis_id": session["analysis_id"]},
        )

    def expire(self, *, owner_id: str, upload_id: str) -> bool:
        """Abort the storage session and expire it once its TTL has elapsed."""

        session = self.sessions.get(owner_id=owner_id, upload_id=upload_id)
        if session is None or session["state"] == UploadSessionState.EXPIRED.value:
            return False
        if session["state"] not in {
            UploadSessionState.CREATED.value,
            UploadSessionState.UPLOADING.value,
        }:
            return False
        expiry = datetime.fromisoformat(str(session["expires_at"]).replace("Z", "+00:00"))
        if expiry > datetime.now(timezone.utc):
            return False

        if session["strategy"] == UploadStrategy.MULTIPART.value:
            self.object_store.abort_multipart_upload(session["object_key"], session["s3_upload_id"])
        else:
            # A direct PUT might have completed even if the browser never called
            # the API completion endpoint, so delete its generated object key.
            self.object_store.delete_object(session["object_key"])
        transitioned = self.sessions.transition(
            owner_id=owner_id,
            upload_id=upload_id,
            expected_state=UploadSessionState(session["state"]),
            new_state=UploadSessionState.EXPIRED,
        )
        if not transitioned:
            return False
        self.analyses.transition(
            owner_id=owner_id,
            analysis_id=session["analysis_id"],
            expected_status=AnalysisStatus.AWAITING_UPLOAD,
            new_status=AnalysisStatus.FAILED,
            error={"code": ErrorCode.UPLOAD_EXPIRED.value},
        )
        self.audit.append(
            owner_id=owner_id,
            event_type="upload.expired",
            actor_id="system",
            target_type="upload",
            target_id=upload_id,
            details={"analysis_id": session["analysis_id"]},
        )
        return True

    def _verify_multipart_parts(self, session: dict[str, Any], submitted: Iterable[Any] | None, expected_size: int):
        if submitted is None:
            raise UploadServiceError(ErrorCode.UPLOAD_PART_INVALID, "Multipart part list is required", status_code=400)
        requested = list(submitted)
        if len(requested) != session["part_count"]:
            raise UploadServiceError(ErrorCode.UPLOAD_PART_MISMATCH, "Uploaded part list is incomplete", status_code=400)
        numbers = [part.part_number for part in requested]
        if numbers != list(range(1, session["part_count"] + 1)):
            raise UploadServiceError(ErrorCode.UPLOAD_PART_MISMATCH, "Part numbers must be consecutive and start at 1", status_code=400)

        server_parts = self.object_store.list_parts(session["object_key"], session["s3_upload_id"])
        server_by_number = {part["part_number"]: part for part in server_parts}
        mismatches = []
        verified = []
        for client_part in requested:
            number = client_part.part_number
            server = server_by_number.get(number)
            expected_part_size = self._expected_part_size(session, expected_size, number)
            if (
                server is None
                or server["size_bytes"] != expected_part_size
                or server.get("etag") != client_part.etag
                or server.get("checksum_sha256") != client_part.checksum_sha256
            ):
                mismatches.append(number)
                continue
            verified.append(
                {
                    "part_number": number,
                    "etag": server["etag"],
                    "checksum_sha256": server["checksum_sha256"],
                }
            )
        if len(server_parts) != session["part_count"]:
            mismatches = sorted(set(mismatches) | set(server_by_number) | set(numbers))
        if mismatches:
            self._restore_uploading(session["owner_id"], session["upload_id"])
            raise UploadServiceError(
                ErrorCode.UPLOAD_PART_MISMATCH, "Uploaded parts do not match the server-verified parts",
                status_code=400, details={"part_numbers": sorted(set(mismatches))},
            )
        return verified

    def _verify_head(self, key: str, expected_size: int, *, multipart: bool) -> Mapping[str, Any]:
        head = self.object_store.head(key)
        if head["content_length"] != expected_size or head["content_length"] > self.config.max_bytes:
            raise UploadServiceError(
                ErrorCode.UPLOAD_SIZE_MISMATCH, "Uploaded file size does not match the declared size", status_code=400
            )
        if multipart and (head.get("checksum_type") != "COMPOSITE" or not head.get("checksum_sha256")):
            raise UploadServiceError(
                ErrorCode.UPLOAD_STORAGE_ERROR, "S3 did not return the expected multipart checksum", status_code=502
            )
        return head

    def _expected_part_size(self, session: Mapping[str, Any], size_bytes: int, part_number: int) -> int:
        if part_number < 1 or part_number > session["part_count"]:
            raise UploadServiceError(ErrorCode.UPLOAD_PART_INVALID, "Part number is outside this upload", status_code=400)
        if session["strategy"] == UploadStrategy.SINGLE.value:
            if part_number != 1:
                raise UploadServiceError(ErrorCode.UPLOAD_PART_INVALID, "Single uploads have only part 1", status_code=400)
            return size_bytes
        if part_number < session["part_count"]:
            return session["part_size"]
        return size_bytes - session["part_size"] * (session["part_count"] - 1)

    def _restore_uploading(self, owner_id: str, upload_id: str) -> None:
        self.sessions.transition(
            owner_id=owner_id, upload_id=upload_id,
            expected_state=UploadSessionState.COMPLETING, new_state=UploadSessionState.UPLOADING,
        )

    def _get_session(self, owner_id: str, upload_id: str) -> dict[str, Any]:
        session = self.sessions.get(owner_id=owner_id, upload_id=upload_id)
        if session is None:
            raise self._not_found()
        return session

    def _check_expiration(self, session: Mapping[str, Any]) -> None:
        expiry = datetime.fromisoformat(str(session["expires_at"]).replace("Z", "+00:00"))
        if expiry <= datetime.now(timezone.utc):
            raise UploadServiceError(ErrorCode.UPLOAD_EXPIRED, "Upload session has expired", status_code=410)

    def _create_response(self, session: Mapping[str, Any]) -> CreateUploadResponse:
        return CreateUploadResponse(
            upload_id=session["upload_id"],
            analysis_id=session["analysis_id"],
            strategy=UploadStrategy(session["strategy"]),
            part_size=session["part_size"],
            part_count=session["part_count"],
            max_concurrency=self.config.max_concurrency,
            expires_at=session["expires_at"],
        )

    @staticmethod
    def _not_found() -> UploadServiceError:
        return UploadServiceError(ErrorCode.NOT_FOUND, "Upload session was not found", status_code=404)

    @staticmethod
    def _storage_error(exc: Exception) -> UploadServiceError:
        return UploadServiceError(ErrorCode.UPLOAD_STORAGE_ERROR, "Upload storage operation failed", status_code=502)


def _is_no_such_upload(exc: Exception) -> bool:
    return isinstance(exc, ClientError) and exc.response.get("Error", {}).get("Code") in {"NoSuchUpload", "404"}
