"""Upload API ownership, multipart validation, and durable completion tests."""

from dataclasses import replace
from datetime import datetime, timezone
from datetime import timedelta

import pytest
from fastapi import HTTPException

from crowdguard_api.auth import get_owner_id
from crowdguard_platform.repositories import (
    AnalysisRepository,
    AuditRepository,
    JobRepository,
    UploadSessionRepository,
)
from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_contracts.upload import UploadSessionState, UploadStrategy
from crowdguard_api.services.sweeper import sweep_expired_uploads
from crowdguard_api.services.uploads import UploadConfig, UploadService

from .conftest import sha256_b64, upload_body


OWNER = {"X-Owner-ID": "owner-a"}


def _create(client, headers=OWNER, **kwargs):
    return client.post("/api/v1/uploads", headers=headers, json=upload_body(**kwargs))


def test_single_upload_creation_uses_generated_key_and_hides_s3_internals(api_environment):
    client, database, object_store, _ = api_environment
    response = _create(client, size=1024, display_name="../../secret footage.mp4")

    assert response.status_code == 201
    body = response.json()
    assert body["strategy"] == "single" and body["part_count"] == 1
    assert "private-s3-upload" not in response.text and "object_key" not in response.text
    record = UploadSessionRepository(database).get(owner_id="owner-a", upload_id=body["upload_id"])
    assert record["object_key"] == f"uploads/{body['analysis_id']}/source"
    assert record["s3_upload_id"] is None
    analysis = AnalysisRepository(database).get(owner_id="owner-a", analysis_id=body["analysis_id"])
    assert analysis["source"]["display_name"] == "../../secret footage.mp4"
    assert analysis["source"]["size_bytes"] == 1024
    assert object_store.created == []
    created_audit = AuditRepository(database).list_for_owner(owner_id="owner-a")
    assert created_audit[0]["details"]["authorization_attested"] is True


def test_multipart_urls_resume_and_owner_scoping(api_environment):
    client, database, object_store, config = api_environment
    size = 2 * config.part_size_bytes + 123
    created = _create(client, size=size)
    assert created.status_code == 201
    body = created.json()
    assert body["strategy"] == "multipart" and body["part_count"] == 3
    key, _, s3_upload_id = object_store.created[0]
    assert s3_upload_id not in created.text

    url_response = client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls",
        headers=OWNER,
        json={"parts": [
            {"part_number": 1, "size_bytes": config.part_size_bytes, "checksum_sha256": sha256_b64()},
            {"part_number": 3, "size_bytes": 123, "checksum_sha256": sha256_b64("B")},
        ]},
    )
    assert url_response.status_code == 200
    assert len(url_response.json()["parts"]) == 2
    assert url_response.json()["parts"][0]["required_headers"]["x-amz-checksum-sha256"] == sha256_b64()
    assert s3_upload_id not in url_response.text

    object_store.parts[(key, s3_upload_id)] = [
        {"part_number": 1, "size_bytes": config.part_size_bytes, "etag": '"p1"', "checksum_sha256": sha256_b64()},
        {"part_number": 3, "size_bytes": 123, "etag": '"p3"', "checksum_sha256": sha256_b64("B")},
    ]
    resumed = client.get(f"/api/v1/uploads/{body['upload_id']}", headers=OWNER)
    assert resumed.status_code == 200
    assert [part["part_number"] for part in resumed.json()["parts"]] == [1, 3]
    assert s3_upload_id not in resumed.text
    assert client.get(f"/api/v1/uploads/{body['upload_id']}", headers={"X-Owner-ID": "owner-b"}).status_code == 404


def test_completion_checks_s3_parts_then_atomically_queues_validation(api_environment):
    client, database, object_store, config = api_environment
    size = config.part_size_bytes + 123
    created = _create(client, size=size)
    body = created.json()
    key, _, s3_upload_id = object_store.created[0]
    parts = [
        {"part_number": 1, "size_bytes": config.part_size_bytes, "etag": '"p1"', "checksum_sha256": sha256_b64()},
        {"part_number": 2, "size_bytes": 123, "etag": '"p2"', "checksum_sha256": sha256_b64("B")},
    ]
    object_store.parts[(key, s3_upload_id)] = parts
    url_response = client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls", headers=OWNER,
        json={"parts": [
            {"part_number": part["part_number"], "size_bytes": part["size_bytes"],
             "checksum_sha256": part["checksum_sha256"]} for part in parts
        ]},
    )
    assert url_response.status_code == 200

    mismatch = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete", headers={**OWNER, "Idempotency-Key": "complete-a"},
        json={"parts": [
            {"part_number": 1, "etag": '"wrong"', "checksum_sha256": sha256_b64()},
            {"part_number": 2, "etag": '"p2"', "checksum_sha256": sha256_b64("B")},
        ]},
    )
    assert mismatch.status_code == 400 and mismatch.json()["code"] == "UPLOAD_PART_MISMATCH"
    assert UploadSessionRepository(database).get(owner_id="owner-a", upload_id=body["upload_id"])["state"] == "uploading"

    success = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete", headers={**OWNER, "Idempotency-Key": "complete-a"},
        json={"parts": [
            {"part_number": 1, "etag": '"p1"', "checksum_sha256": sha256_b64()},
            {"part_number": 2, "etag": '"p2"', "checksum_sha256": sha256_b64("B")},
        ], "checksum_sha256": "C" * 43 + "="},
    )
    assert success.status_code == 200
    assert success.json()["state"] == "uploaded"
    assert success.json()["analysis_status"] == "validating"
    session = UploadSessionRepository(database).get(owner_id="owner-a", upload_id=body["upload_id"])
    assert session["expected_source_sha256"] == "C" * 43 + "="
    assert AnalysisRepository(database).get(owner_id="owner-a", analysis_id=body["analysis_id"])["status"] == "validating"
    jobs = JobRepository(database)
    queued = jobs.get(owner_id="owner-a", job_id=f"validate-{body['analysis_id']}")
    assert queued["job_type"] == "validate_upload" and queued["status"] == "queued"
    assert len(AuditRepository(database).list_for_owner(owner_id="owner-a")) >= 1
    repeat = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete", headers={**OWNER, "Idempotency-Key": "complete-a"},
        json={"parts": []},
    )
    assert repeat.status_code == 200 and repeat.json() == success.json()
    events = AuditRepository(database).list_for_owner(owner_id="owner-a")
    assert sum(item["event_type"] == "upload.completed" for item in events) == 1
    assert len(object_store.completed) == 1


def test_attestation_size_type_and_quota_guards(api_environment):
    client, _, _, config = api_environment
    invalid_attestation = upload_body()
    invalid_attestation["authorization_attested"] = False
    assert client.post("/api/v1/uploads", headers=OWNER, json=invalid_attestation).status_code == 422
    too_large = _create(client, size=config.max_bytes + 1)
    assert too_large.status_code == 413 and too_large.json()["code"] == "UPLOAD_TOO_LARGE"
    wrong_type = _create(client, size=1024, content_type="text/plain")
    assert wrong_type.status_code == 415 and wrong_type.json()["code"] == "UPLOAD_TYPE_NOT_ALLOWED"


def test_create_idempotency_and_active_upload_quota(api_environment):
    client, _, _, _ = api_environment
    first = client.post(
        "/api/v1/uploads", headers={**OWNER, "Idempotency-Key": "create-a"}, json=upload_body()
    )
    repeated = client.post(
        "/api/v1/uploads", headers={**OWNER, "Idempotency-Key": "create-a"}, json=upload_body()
    )
    assert first.status_code == repeated.status_code == 201
    assert first.json() == repeated.json()

    second = _create(client)
    third = _create(client)
    fourth = _create(client)
    assert second.status_code == third.status_code == 201
    assert fourth.status_code == 429 and fourth.json()["code"] == "QUOTA_EXCEEDED"


def test_single_put_completion_and_abort_are_owner_scoped(api_environment):
    client, database, object_store, _ = api_environment
    created = client.post(
        "/api/v1/uploads", headers=OWNER,
        json=upload_body(size=1024),
    )
    body = created.json()
    part_url = client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls", headers=OWNER,
        json={"parts": [{"part_number": 1, "size_bytes": 1024, "checksum_sha256": sha256_b64()}]},
    )
    assert part_url.status_code == 200
    key = f"uploads/{body['analysis_id']}/source"
    object_store.objects[key] = {"content_length": 1024, "checksum_sha256": sha256_b64()}
    completed = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete",
        headers={**OWNER, "Idempotency-Key": "single-complete"},
        json={"checksum_sha256": sha256_b64()},
    )
    assert completed.status_code == 200 and completed.json()["state"] == "uploaded"
    assert client.delete(
        f"/api/v1/uploads/{body['upload_id']}", headers={"X-Owner-ID": "owner-b"}
    ).status_code == 404

    pending = _create(client, size=9 * 1024 * 1024)
    pending_body = pending.json()
    deleted = client.delete(f"/api/v1/uploads/{pending_body['upload_id']}", headers=OWNER)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/uploads/{pending_body['upload_id']}", headers=OWNER).json()["state"] == "aborted"
    assert object_store.aborted
    assert AnalysisRepository(database).get(
        owner_id="owner-a", analysis_id=pending_body["analysis_id"]
    )["status"] == "cancelled"


def test_single_put_can_defer_a_missing_storage_checksum_to_worker_validation(api_environment):
    client, database, object_store, config = api_environment
    client.app.state.upload_service.config = replace(
        config, defer_missing_single_put_checksum_to_worker=True
    )
    body = _create(client, size=1024).json()
    assert client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls",
        headers=OWNER,
        json={"parts": [{"part_number": 1, "size_bytes": 1024, "checksum_sha256": sha256_b64()}]},
    ).status_code == 200
    key = f"uploads/{body['analysis_id']}/source"
    object_store.objects[key] = {"content_length": 1024, "checksum_sha256": None}

    completed = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete",
        headers={**OWNER, "Idempotency-Key": "deferred-single-complete"},
        json={"checksum_sha256": sha256_b64()},
    )

    assert completed.status_code == 200
    assert completed.json()["analysis_status"] == "validating"
    session = UploadSessionRepository(database).get(owner_id="owner-a", upload_id=body["upload_id"])
    assert session["expected_source_sha256"] == sha256_b64()


def test_single_put_deferred_checksum_never_accepts_a_reported_mismatch(api_environment):
    client, _, object_store, config = api_environment
    client.app.state.upload_service.config = replace(
        config, defer_missing_single_put_checksum_to_worker=True
    )
    body = _create(client, size=1024).json()
    assert client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls",
        headers=OWNER,
        json={"parts": [{"part_number": 1, "size_bytes": 1024, "checksum_sha256": sha256_b64()}]},
    ).status_code == 200
    key = f"uploads/{body['analysis_id']}/source"
    object_store.objects[key] = {"content_length": 1024, "checksum_sha256": sha256_b64("B")}

    mismatch = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete",
        headers={**OWNER, "Idempotency-Key": "mismatched-single-complete"},
        json={"checksum_sha256": sha256_b64()},
    )

    assert mismatch.status_code == 400
    assert mismatch.json()["code"] == "UPLOAD_PART_MISMATCH"


def test_missing_single_put_checksum_fallback_is_opt_in(monkeypatch):
    monkeypatch.delenv("CROWDGUARD_DEFER_MISSING_SINGLE_PUT_CHECKSUM_TO_WORKER", raising=False)
    assert UploadConfig.from_env().defer_missing_single_put_checksum_to_worker is False

    monkeypatch.setenv("CROWDGUARD_DEFER_MISSING_SINGLE_PUT_CHECKSUM_TO_WORKER", "true")
    assert UploadConfig.from_env().defer_missing_single_put_checksum_to_worker is True


def test_completion_reconciles_s3_success_after_database_commit_loss(api_environment, monkeypatch):
    client, database, object_store, config = api_environment
    size = config.part_size_bytes + 123
    created = _create(client, size=size)
    body = created.json()
    key, _, s3_upload_id = object_store.created[0]
    parts = [
        {"part_number": 1, "size_bytes": config.part_size_bytes, "etag": '"p1"', "checksum_sha256": sha256_b64()},
        {"part_number": 2, "size_bytes": 123, "etag": '"p2"', "checksum_sha256": sha256_b64("B")},
    ]
    object_store.parts[(key, s3_upload_id)] = parts
    client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls", headers=OWNER,
        json={"parts": [
            {"part_number": part["part_number"], "size_bytes": part["size_bytes"],
             "checksum_sha256": part["checksum_sha256"]} for part in parts
        ]},
    )

    sessions = client.app.state.upload_service.sessions
    commit = sessions.commit_uploaded
    calls = {"count": 0}

    def lose_first_database_commit(**kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return False
        return commit(**kwargs)

    monkeypatch.setattr(sessions, "commit_uploaded", lose_first_database_commit)
    payload = {"parts": [
        {"part_number": 1, "etag": '"p1"', "checksum_sha256": sha256_b64()},
        {"part_number": 2, "etag": '"p2"', "checksum_sha256": sha256_b64("B")},
    ], "checksum_sha256": "C" * 43 + "="}
    first = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete", headers={**OWNER, "Idempotency-Key": "crash-complete"},
        json=payload,
    )
    assert first.status_code == 409
    assert UploadSessionRepository(database).get(owner_id="owner-a", upload_id=body["upload_id"])["state"] == "completing"

    retry = client.post(
        f"/api/v1/uploads/{body['upload_id']}/complete", headers={**OWNER, "Idempotency-Key": "crash-complete"},
        json=payload,
    )
    assert retry.status_code == 200 and retry.json()["state"] == "uploaded"
    assert len(object_store.completed) == 1
    assert JobRepository(database).get(owner_id="owner-a", job_id=f"validate-{body['analysis_id']}") is not None
    events = AuditRepository(database).list_for_owner(owner_id="owner-a")
    assert sum(item["event_type"] == "upload.completed" for item in events) == 1


def test_create_rate_limit_and_presigned_urls_are_not_logged(api_environment, caplog):
    client, _, _, _ = api_environment
    stable = client.post(
        "/api/v1/uploads", headers={**OWNER, "Idempotency-Key": "stable-create"}, json=upload_body(size=100)
    )
    for _ in range(19):
        assert _create(client, size=100, content_type="text/plain").status_code == 415
    repeated = client.post(
        "/api/v1/uploads", headers={**OWNER, "Idempotency-Key": "stable-create"}, json=upload_body(size=100)
    )
    assert repeated.status_code == 201 and repeated.json() == stable.json()
    limited = _create(client, size=100, content_type="text/plain")
    assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"

    owner_b = {"X-Owner-ID": "owner-b"}
    created = _create(client, headers=owner_b, size=1024)
    body = created.json()
    response = client.post(
        f"/api/v1/uploads/{body['upload_id']}/part-urls", headers=owner_b,
        json={"parts": [{"part_number": 1, "size_bytes": 1024, "checksum_sha256": sha256_b64()}]},
    )
    assert response.status_code == 200
    assert "opaque=do-not-log" not in caplog.text


def test_upload_sweeper_aborts_expired_multipart_sessions_idempotently(api_environment):
    _, database, object_store, _ = api_environment
    now = datetime.now(timezone.utc)
    analysis_id, upload_id, s3_upload_id = "analysis-expired", "upload-expired", "private-s3-expired"
    analyses = AnalysisRepository(database)
    sessions = UploadSessionRepository(database)
    analyses.create(
        owner_id="owner-a", analysis_id=analysis_id,
        status=AnalysisStatus.AWAITING_UPLOAD, created_at=now,
    )
    sessions.create(
        owner_id="owner-a", upload_id=upload_id, analysis_id=analysis_id,
        state=UploadSessionState.UPLOADING, strategy=UploadStrategy.MULTIPART,
        part_size=8 * 1024 * 1024, part_count=2,
        expires_at=now - timedelta(seconds=1),
        object_key=f"uploads/{analysis_id}/source", s3_upload_id=s3_upload_id,
        created_at=now - timedelta(hours=1),
    )

    class Candidates:
        def list_expired_uploads(self, *, now, limit):
            return [{"owner_id": "owner-a", "upload_id": upload_id}]

    service = UploadService(
        sessions=sessions,
        analyses=analyses,
        audit=AuditRepository(database),
        object_store=object_store,
    )
    first = sweep_expired_uploads(service=service, candidates=Candidates(), now=now)
    second = sweep_expired_uploads(service=service, candidates=Candidates(), now=now)
    assert first.examined == 1 and first.expired == 1 and first.failed == 0
    assert second.expired == 0
    assert object_store.aborted == [(f"uploads/{analysis_id}/source", s3_upload_id)]
    assert sessions.get(owner_id="owner-a", upload_id=upload_id)["state"] == "expired"
    assert analyses.get(owner_id="owner-a", analysis_id=analysis_id)["status"] == "failed"
    assert sum(
        record["event_type"] == "upload.expired"
        for record in AuditRepository(database).list_for_owner(owner_id="owner-a")
    ) == 1


def test_missing_owner_header_is_rejected(api_environment):
    client, _, _, _ = api_environment
    assert _create(client, headers={}).status_code == 401


def test_default_owner_dependency_cannot_be_switched_by_request_header(monkeypatch):
    monkeypatch.setenv("CROWDGUARD_OPERATOR_OWNER_ID", "configured-operator")
    assert get_owner_id("configured-operator") == "configured-operator"
    assert get_owner_id(None) == "configured-operator"
    with pytest.raises(HTTPException) as error:
        get_owner_id("attacker-selected-owner")
    assert error.value.status_code == 401


def test_browser_cors_preflight_allows_the_configured_web_origin_and_required_headers(api_environment):
    client, _, _, _ = api_environment
    preflight_headers = {
        "Origin": "http://127.0.0.1:4173",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,idempotency-key,x-owner-id",
    }

    allowed = client.options("/api/v1/uploads", headers=preflight_headers)
    denied = client.options(
        "/api/v1/uploads",
        headers={**preflight_headers, "Origin": "https://unlisted.example"},
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:4173"
    assert "POST" in allowed.headers["access-control-allow-methods"]
    assert {"content-type", "idempotency-key", "x-owner-id"} <= set(
        item.strip().lower() for item in allowed.headers["access-control-allow-headers"].split(",")
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers
