"""Analysis lifecycle, results, artifact, zone-config, and retention API tests."""

from __future__ import annotations

import hashlib
import runpy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crowdguard_contracts.analysis import AnalysisStatus, ZoneConfigCreate, ZoneDefinition
from crowdguard_contracts.assessment import AssessmentStatus, PolicyRef, RiskLevel, ZoneRiskAssessment
from crowdguard_contracts.features import DataQuality, DataQualityState, ZONE_WINDOW_FEATURES_V1, Window
from crowdguard_contracts.results import (
    FeatureBlock,
    PolicyInfo,
    ResultsResponse,
    ZoneWindowResult,
)
from crowdguard_platform.repositories import (
    AnalysisRepository,
    ArtifactRepository,
    AuditRepository,
    JobRepository,
    ZoneConfigRepository,
)

from .conftest import upload_body


OWNER = {"X-Owner-ID": "owner-a"}


def _valid_zone_payload(name="Main venue"):
    return {
        "name": name,
        "camera_id": "cam-a",
        "zones": [{
            "zone_id": "A",
            "points": [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]],
        }],
    }


def _ready_analysis(client, database, *, owner=OWNER):
    created = client.post("/api/v1/uploads", headers=owner, json=upload_body())
    assert created.status_code == 201
    analysis_id = created.json()["analysis_id"]
    analyses = AnalysisRepository(database)
    assert analyses.transition(
        owner_id=owner["X-Owner-ID"], analysis_id=analysis_id,
        expected_status=AnalysisStatus.AWAITING_UPLOAD, new_status=AnalysisStatus.VALIDATING,
    )
    assert analyses.transition(
        owner_id=owner["X-Owner-ID"], analysis_id=analysis_id,
        expected_status=AnalysisStatus.VALIDATING, new_status=AnalysisStatus.READY,
        source={
            "display_name": "event.mp4", "size_bytes": 1024, "content_type": "video/mp4",
            "duration_s": 2.0, "fps": 10.0, "width": 320, "height": 240,
            "codec": "mp4v", "frame_count": 20,
        },
    )
    return analysis_id


def _create_zone(client, *, name="Main venue", owner=OWNER):
    response = client.post("/api/v1/zone-configs", headers=owner, json=_valid_zone_payload(name))
    assert response.status_code == 201, response.text
    return response.json()


def _result_response(analysis_id, run_id, zone_config, window_count=3):
    windows = []
    for index in range(window_count):
        windows.append(ZoneWindowResult(
            analysis_id=analysis_id,
            run_id=run_id,
            camera_id="cam-a",
            zone_id="A",
            window=Window(index=index, start_s=float(index), end_s=float(index + 1)),
            features=FeatureBlock(
                schema_id=ZONE_WINDOW_FEATURES_V1.id,
                schema_version=ZONE_WINDOW_FEATURES_V1.version,
                values={column: index for column in ZONE_WINDOW_FEATURES_V1.columns},
                units=ZONE_WINDOW_FEATURES_V1.units,
            ),
            data_quality=DataQuality(state=DataQualityState.OK, frames_expected=10, frames_decoded=10),
            assessment=ZoneRiskAssessment(
                level=RiskLevel.LOW,
                assessment_status=AssessmentStatus.DEMONSTRATION,
                policy=PolicyRef(id="fixture-demo", version="1.0.0"),
            ),
        ))
    return ResultsResponse(
        analysis_id=analysis_id,
        run_id=run_id,
        source={"display_name": "event.mp4", "size_bytes": 1024, "duration_s": 3, "fps": 10,
                "width": 320, "height": 240, "codec": "h264", "frame_count": 30},
        zone_config={"id": zone_config.id, "version": zone_config.version, "sha256": zone_config.sha256},
        feature_schema=ZONE_WINDOW_FEATURES_V1,
        models=[],
        policy=PolicyInfo(
            id="fixture-demo", version="1.0.0", assessment_status=AssessmentStatus.DEMONSTRATION,
            sha256="a" * 64,
        ),
        windows=windows,
    )


def _seed_completed(client, database, object_store, *, analysis_id="analysis-result", owner_id="owner-a",
                    created_at=None, with_clips=False, levels=()):
    owner = {"X-Owner-ID": owner_id}
    zones = ZoneConfigRepository(database)
    zone = zones.create(
        owner_id=owner_id,
        config_id=f"zones-{analysis_id}",
        config=ZoneConfigCreate.model_validate(_valid_zone_payload()),
    )
    source = {
        "display_name": "event.mp4", "size_bytes": 1024, "content_type": "video/mp4",
        "duration_s": 3.0, "fps": 10.0, "width": 320, "height": 240,
        "codec": "mp4v", "frame_count": 30,
    }
    AnalysisRepository(database).create(
        owner_id=owner_id,
        analysis_id=analysis_id,
        status=AnalysisStatus.PROCESSING,
        source=source,
        zone_config_id=zone.id,
        zone_config_version=zone.version,
        created_at=created_at,
    )
    result = _result_response(analysis_id, "run-a", zone)
    for row, level in zip(result.windows, levels):
        row.assessment = row.assessment.model_copy(update={"level": RiskLevel(level)})
    extra = []
    if with_clips:
        result.incident_clip_count = 1
        key = f"analyses/{analysis_id}/runs/run-a/incident_clips.zip"
        object_store.objects[key] = b"fixture"
        extra.append({"name": "incident_clips.zip", "object_key": key, "content_type": "application/zip",
                      "sha256": hashlib.sha256(b"fixture").hexdigest(), "size_bytes": 7})
    raw = result.model_dump_json(exclude=None if with_clips else {"incident_clip_count"}).encode("utf-8")
    object_key = f"analyses/{analysis_id}/runs/run-a/results.json"
    object_store.objects[object_key] = raw
    manifest_key = f"analyses/{analysis_id}/runs/run-a/manifest.json"
    object_store.objects[manifest_key] = b"{}"
    ArtifactRepository(database).register_run(
        owner_id=owner_id,
        analysis_id=analysis_id,
        run_id="run-a",
        artifacts=[
            *extra,
            {"name": "results.json", "object_key": object_key, "sha256": hashlib.sha256(raw).hexdigest(),
             "size_bytes": len(raw), "content_type": "application/json"},
            {"name": "manifest.json", "object_key": manifest_key, "sha256": hashlib.sha256(b"{}").hexdigest(),
             "size_bytes": 2, "content_type": "application/json"},
        ],
        completed_at=created_at,
    )
    return zone, result


def _patch_store_io(monkeypatch, object_store):
    if not hasattr(object_store, "deleted_prefixes"):
        object_store.deleted_prefixes = []

    def get_to_file(key, path):
        Path(path).write_bytes(object_store.objects[key])

    def presign_get(key, *, expires_in, filename=None):
        return {"url": f"https://s3.example.test/{key}?ttl={expires_in}"}

    def delete_prefix(prefix):
        object_store.deleted_prefixes.append(prefix)
        for key in list(object_store.objects):
            if key.startswith(prefix):
                del object_store.objects[key]

    monkeypatch.setattr(object_store, "get_to_file", get_to_file, raising=False)
    monkeypatch.setattr(object_store, "presign_get", presign_get, raising=False)
    monkeypatch.setattr(object_store, "delete_prefix", delete_prefix, raising=False)


def test_list_analyses_filters_status_paginates_and_scopes_owner(api_environment):
    client, database, _object_store, _config = api_environment
    first_ready = _ready_analysis(client, database)
    second_ready = _ready_analysis(client, database)
    pending = client.post("/api/v1/uploads", headers=OWNER, json=upload_body())
    assert pending.status_code == 201
    other_ready = _ready_analysis(client, database, owner={"X-Owner-ID": "owner-b"})

    first_page = client.get("/api/v1/analyses?status=ready&limit=1&offset=0", headers=OWNER)
    second_page = client.get("/api/v1/analyses?status=ready&limit=1&offset=1", headers=OWNER)

    assert first_page.status_code == 200
    assert second_page.status_code == 200
    assert len(first_page.json()) == len(second_page.json()) == 1
    listed = first_page.json() + second_page.json()
    assert {row["analysis_id"] for row in listed} == {first_ready, second_ready}
    assert {row["status"] for row in listed} == {"ready"}
    assert other_ready not in {row["analysis_id"] for row in listed}


def test_start_is_ready_only_idempotent_and_owner_scoped(api_environment):
    client, database, _object_store, _config = api_environment
    analysis_id = _ready_analysis(client, database)
    zone = _create_zone(client)

    first = client.post(
        f"/api/v1/analyses/{analysis_id}/start", headers=OWNER,
        json={"zone_config_id": zone["id"]},
    )
    second = client.post(
        f"/api/v1/analyses/{analysis_id}/start", headers=OWNER,
        json={"zone_config_id": zone["id"]},
    )
    different_zone = _create_zone(client, name="Alternative venue")
    conflicting_start = client.post(
        f"/api/v1/analyses/{analysis_id}/start", headers=OWNER,
        json={"zone_config_id": different_zone["id"]},
    )

    assert first.status_code == 200 and first.json()["status"] == "queued"
    assert second.status_code == 200 and second.json()["status"] == "queued"
    assert conflicting_start.status_code == 409 and conflicting_start.json()["code"] == "INVALID_STATE"
    assert first.json()["zone_config"]["sha256"] == zone["sha256"]
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM jobs WHERE analysis_id=?", (analysis_id,)).fetchone()[0] == 1
    assert any(
        item["event_type"] == "analysis.start" and item["target_id"] == analysis_id
        for item in AuditRepository(database).list_for_owner(owner_id="owner-a")
    )
    assert client.get(f"/api/v1/analyses/{analysis_id}", headers={"X-Owner-ID": "owner-b"}).status_code == 404


def test_start_rejects_non_ready_and_missing_zone_without_enqueuing(api_environment):
    client, database, _object_store, _config = api_environment
    created = client.post("/api/v1/uploads", headers=OWNER, json=upload_body())
    analysis_id = created.json()["analysis_id"]

    not_ready = client.post(
        f"/api/v1/analyses/{analysis_id}/start", headers=OWNER,
        json={"zone_config_id": "missing-zone"},
    )
    assert not_ready.status_code == 409 and not_ready.json()["code"] == "INVALID_STATE"

    ready_id = _ready_analysis(client, database)
    missing_zone = client.post(
        f"/api/v1/analyses/{ready_id}/start", headers=OWNER,
        json={"zone_config_id": "missing-zone"},
    )
    assert missing_zone.status_code == 422 and missing_zone.json()["code"] == "ZONE_CONFIG_INVALID"
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM jobs WHERE analysis_id=?", (ready_id,)).fetchone()[0] == 0


def test_cancel_is_idempotent_and_status_is_owner_scoped(api_environment):
    client, database, _object_store, _config = api_environment
    analysis_id = _ready_analysis(client, database)
    zone = _create_zone(client)
    client.post(f"/api/v1/analyses/{analysis_id}/start", headers=OWNER, json={"zone_config_id": zone["id"]})

    first = client.post(f"/api/v1/analyses/{analysis_id}/cancel", headers=OWNER)
    second = client.post(f"/api/v1/analyses/{analysis_id}/cancel", headers=OWNER)
    status = client.get(f"/api/v1/analyses/{analysis_id}", headers=OWNER)

    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == second.json()["status"] == "cancelled"
    assert first.json()["error"] is None
    assert status.json()["status"] == "cancelled"
    with database.connect() as connection:
        queued_job = connection.execute("SELECT status FROM jobs WHERE analysis_id=?", (analysis_id,)).fetchone()
    assert queued_job["status"] == "cancelled"
    cancel_events = [item for item in AuditRepository(database).list_for_owner(owner_id="owner-a")
                     if item["event_type"] == "analysis.cancel" and item["target_id"] == analysis_id]
    assert len(cancel_events) == 1
    assert client.get(f"/api/v1/analyses/{analysis_id}", headers={"X-Owner-ID": "owner-b"}).status_code == 404


def test_cancel_before_validation_uses_upload_abort_endpoint(api_environment):
    client, _database, _object_store, _config = api_environment
    response = client.post(
        "/api/v1/uploads", headers=OWNER, json=upload_body()
    )
    analysis_id = response.json()["analysis_id"]

    cancel = client.post(f"/api/v1/analyses/{analysis_id}/cancel", headers=OWNER)

    assert cancel.status_code == 409 and cancel.json()["code"] == "INVALID_STATE"


def test_zone_config_create_list_get_and_invalid_polygon(api_environment):
    client, _database, _object_store, _config = api_environment
    created = client.post("/api/v1/zone-configs", headers=OWNER, json=_valid_zone_payload())
    assert created.status_code == 201
    config_id = created.json()["id"]

    listing = client.get("/api/v1/zone-configs", headers=OWNER)
    fetched = client.get(f"/api/v1/zone-configs/{config_id}?version=1", headers=OWNER)
    other_owner = client.get(f"/api/v1/zone-configs/{config_id}", headers={"X-Owner-ID": "owner-b"})
    hidden_invalid_version = client.get(
        f"/api/v1/zone-configs/{config_id}?version=0", headers={"X-Owner-ID": "owner-b"}
    )
    invalid = client.post("/api/v1/zone-configs", headers=OWNER, json={
        "name": "bad polygon", "camera_id": "cam-a",
        "zones": [{"zone_id": "A", "points": [[0, 0], [1, 1], [0, 1], [1, 0]]}],
    })

    assert listing.status_code == fetched.status_code == 200
    assert [item["id"] for item in listing.json()] == [config_id]
    assert fetched.json()["sha256"] == created.json()["sha256"]
    assert other_owner.status_code == 404
    assert hidden_invalid_version.status_code == 404
    assert invalid.status_code == 422 and invalid.json()["code"] == "ZONE_CONFIG_INVALID"


def test_camera_reference_is_validated_and_survives_zone_listing(api_environment):
    client, *_ = api_environment
    ref = {"width": 1600, "height": 900, "fingerprint": "af" * 32}
    payload = {**_valid_zone_payload(), "camera_reference": ref}
    response = client.post("/api/v1/zone-configs", headers=OWNER, json=payload)
    assert response.status_code == 201
    assert response.json()["camera_reference"] == ref
    assert client.get("/api/v1/zone-configs", headers=OWNER).json()[0]["camera_reference"] == ref
    ref["fingerprint"] = "not-a-view"
    assert client.post("/api/v1/zone-configs", headers=OWNER, json=payload).status_code == 422


def test_preview_frame_is_presigned_only_for_owned_analysis(api_environment, monkeypatch):
    client, database, object_store, _config = api_environment
    analysis_id = _ready_analysis(client, database)
    _patch_store_io(monkeypatch, object_store)
    preview_key = f"analyses/{analysis_id}/preview.jpg"
    object_store.objects[preview_key] = {"content_length": 12}
    repo = AnalysisRepository(database)
    source = repo.get(owner_id="owner-a", analysis_id=analysis_id)["source"]
    draft = {"zone_id": "auto-1", "points": [[.2, .3], [.4, .2], [.6, .8], [.1, .7]]}
    quality = {"sampled_frames": 7, "width": 1600, "height": 900, "flags": ["dark"], "fingerprint": "af" * 32}
    assert repo.transition(owner_id="owner-a", analysis_id=analysis_id, expected_status="ready",
                           new_status="ready", source={**source, "camera_quality": quality, "zone_suggestions": {
                               "sampled_frames": 7, "zones": [draft],
                           }})

    response = client.get(f"/api/v1/analyses/{analysis_id}/preview-frame", headers=OWNER)
    foreign = client.get(
        f"/api/v1/analyses/{analysis_id}/preview-frame", headers={"X-Owner-ID": "owner-b"}
    )

    assert response.status_code == 200 and response.json()["analysis_id"] == analysis_id
    assert response.json()["zone_suggestions"]["zones"][0]["points"] == draft["points"]
    assert response.json()["camera_quality"] == quality
    assert "https://s3.example.test/" in response.json()["url"]
    assert foreign.status_code == 404


def test_review_queue_scopes_escalations_and_detects_conflicts(api_environment, monkeypatch):
    client, database, store, _ = api_environment
    _patch_store_io(monkeypatch, store)
    _seed_completed(client, database, store, levels=["MEDIUM", "MEDIUM", "HIGH"])
    base = "/api/v1/analyses/analysis-result"
    path = base + "/incident-reviews"
    foreign = {"X-Owner-ID": "owner-b"}
    assert client.get(path, headers=foreign).status_code == 404
    items = client.get(path, headers=OWNER).json()
    assert [(r["window_index"], r["status"], r["revision"]) for r in items] == [(0, "open", 0), (2, "open", 0)]
    edit = dict(run_id="run-a", zone_id="A", window_index=2, revision=0, status="follow_up", note="Check entry")
    assert client.post(path, headers=foreign, json=edit).status_code == 404
    for change in ({"window_index": 1}, {"zone_id": "unknown"}, {"run_id": "older"}):
        assert client.post(path, headers=OWNER, json={**edit, **change}).status_code == 404
    for change in ({"status": "LOW"}, {"note": "x" * 501}):
        assert client.post(path, headers=OWNER, json={**edit, **change}).status_code == 422
    saved = client.post(path, headers=OWNER, json=edit).json()
    assert saved["revision"] == 1 and saved["updated_at"]
    assert client.post(path, headers=OWNER, json={**edit, "note": "overwrite"}).status_code == 409
    assert client.get(path, headers=OWNER).json()[1] == saved
    for revision, status in enumerate(("reviewed", "open"), start=1):
        response = client.post(path, headers=OWNER, json={**edit, "revision": revision, "status": status})
        assert response.json()["status"] == status and response.json()["revision"] == revision + 1
    assert client.get(base + "/results", headers=OWNER).json()["windows"][2]["assessment"]["level"] == "HIGH"
    assert client.delete(base, headers=OWNER).status_code == 204
    assert client.get(path, headers=OWNER).status_code == 404
    with database.connect() as conn:
        assert not conn.execute("SELECT 1 FROM incident_reviews").fetchall()


def test_two_recordings_keep_same_window_reviews_and_artifacts_private(api_environment, monkeypatch):
    client, database, store, _ = api_environment
    _patch_store_io(monkeypatch, store)
    # Intentionally collide on run ID, camera, window and zone across the analyses.
    foreign = {"X-Owner-ID": "owner-b"}
    for key in ("east", "west"):
        _seed_completed(client, database, store, analysis_id=key, with_clips=True, levels=["HIGH"])
        base = f"/api/v1/analyses/{key}"
        edit = dict(run_id="run-a", zone_id="A", window_index=0, revision=0,
                    status="reviewed", note=f"Reviewed {key}")
        path = base + "/incident-reviews"
        assert client.post(path, headers=OWNER, json=edit).status_code == 200
        assert client.get(path, headers=foreign).status_code == 404
        assert client.post(path, headers=foreign, json={**edit, "revision": 1, "note": "changed"}).status_code == 404
        for artifact in ("results.json", "manifest.json", "incident_clips.zip"):
            url = f"{base}/artifacts/{artifact}"
            assert client.get(url, headers=foreign).status_code == 404
            assert f"/{key}/runs/run-a/{artifact}?" in client.get(url, headers=OWNER).json()["url"]

    for key in ("east", "west"):
        base = f"/api/v1/analyses/{key}"
        reviews = client.get(base + "/incident-reviews", headers=OWNER).json()
        assert [(item["note"], item["revision"]) for item in reviews] == [(f"Reviewed {key}", 1)]
        assert client.delete(base, headers=OWNER).status_code == 204
        assert client.get(base + "/incident-reviews", headers=OWNER).status_code == 404
        assert client.get(base + "/artifacts/incident_clips.zip", headers=OWNER).status_code == 404
    assert not store.objects


def test_incident_download_requires_owner_and_registered_archive(api_environment, monkeypatch):
    client, database, store, _ = api_environment
    _patch_store_io(monkeypatch, store)
    _seed_completed(client, database, store, analysis_id="clips", with_clips=True)
    _seed_completed(client, database, store, analysis_id="older")
    base = "/api/v1/analyses/"
    path = "/artifacts/incident_clips.zip"
    assert client.get(base + "clips/results?limit=1", headers=OWNER).json()["incident_clip_count"] == 1
    assert client.get(base + "older/results", headers=OWNER).json()["incident_clip_count"] == 0
    assert client.get(base + "older" + path, headers=OWNER).status_code == 404
    assert client.get(base + "clips" + path, headers={"X-Owner-ID": "owner-b"}).status_code == 404
    link = client.get(base + "clips" + path, headers=OWNER)
    assert link.status_code == 200 and link.json()["name"] == "incident_clips.zip"
    assert "/analyses/clips/runs/run-a/incident_clips.zip?" in link.json()["url"]


def test_results_are_paginated_from_registered_run_and_artifacts_are_enum_scoped(api_environment, monkeypatch):
    client, database, object_store, _config = api_environment
    _patch_store_io(monkeypatch, object_store)
    zone, result = _seed_completed(client, database, object_store)
    analysis_id = result.analysis_id

    first = client.get(f"/api/v1/analyses/{analysis_id}/results?limit=2", headers=OWNER)
    next_page = client.get(
        f"/api/v1/analyses/{analysis_id}/results?limit=2&cursor={first.json()['next_cursor']}", headers=OWNER
    )
    artifact = client.get(f"/api/v1/analyses/{analysis_id}/artifacts/manifest.json", headers=OWNER)
    unknown = client.get(f"/api/v1/analyses/{analysis_id}/artifacts/source.mp4", headers=OWNER)
    foreign = client.get(
        f"/api/v1/analyses/{analysis_id}/results", headers={"X-Owner-ID": "owner-b"}
    )
    foreign_bad_limit = client.get(
        f"/api/v1/analyses/{analysis_id}/results?limit=0", headers={"X-Owner-ID": "owner-b"}
    )

    assert first.status_code == next_page.status_code == 200
    assert [item["window"]["index"] for item in first.json()["windows"]] == [0, 1]
    assert first.json()["next_cursor"]
    assert [item["window"]["index"] for item in next_page.json()["windows"]] == [2]
    assert next_page.json()["next_cursor"] is None
    assert artifact.status_code == 200 and artifact.json()["name"] == "manifest.json"
    assert "https://s3.example.test/" in artifact.json()["url"]
    audit = AuditRepository(database).list_for_owner(owner_id="owner-a")
    download_events = [item for item in audit if item["event_type"] == "artifact.download_url_issued"]
    assert download_events and all("url" not in item["details"] for item in download_events)
    assert unknown.status_code == 404
    assert foreign.status_code == 404
    assert foreign_bad_limit.status_code == 404
    bad_cursor = client.get(
        f"/api/v1/analyses/{analysis_id}/results?cursor=not-a-valid-cursor", headers=OWNER
    )
    assert bad_cursor.status_code == 400 and bad_cursor.json()["code"] == "VALIDATION_ERROR"

    object_store.objects[f"analyses/{analysis_id}/runs/run-a/results.json"] = b"altered"
    corrupted = client.get(f"/api/v1/analyses/{analysis_id}/results", headers=OWNER)
    assert corrupted.status_code == 503 and corrupted.json()["code"] == "PROCESSING_FAILED"


def test_delete_removes_only_target_storage_and_rows_and_keeps_audit(api_environment, monkeypatch):
    client, database, object_store, _config = api_environment
    _patch_store_io(monkeypatch, object_store)
    _, result = _seed_completed(client, database, object_store)
    other_id = "analysis-keep"
    AnalysisRepository(database).create(owner_id="owner-a", analysis_id=other_id, status=AnalysisStatus.READY)
    object_store.objects[f"uploads/{result.analysis_id}/source"] = b"source"
    object_store.objects[f"analyses/{other_id}/preview.jpg"] = b"keep"

    response = client.delete(f"/api/v1/analyses/{result.analysis_id}", headers=OWNER)
    repeated = client.delete(f"/api/v1/analyses/{result.analysis_id}", headers=OWNER)
    analyses = AnalysisRepository(database)

    assert response.status_code == 204
    assert repeated.status_code == 404
    assert analyses.get(owner_id="owner-a", analysis_id=result.analysis_id) is None
    assert analyses.get(owner_id="owner-a", analysis_id=other_id)["status"] == "ready"
    assert object_store.objects == {f"analyses/{other_id}/preview.jpg": b"keep"}
    audit = AuditRepository(database).list_for_owner(owner_id="owner-a")
    assert any(item["event_type"] == "analysis.delete" and item["target_id"] == result.analysis_id for item in audit)


def test_delete_rejects_active_analysis_without_deleting_storage(api_environment, monkeypatch):
    client, database, object_store, _config = api_environment
    _patch_store_io(monkeypatch, object_store)
    analysis_id = _ready_analysis(client, database)
    key = f"analyses/{analysis_id}/preview.jpg"
    object_store.objects[key] = {"content_length": 12}

    response = client.delete(f"/api/v1/analyses/{analysis_id}", headers=OWNER)

    assert response.status_code == 409 and response.json()["code"] == "INVALID_STATE"
    assert key in object_store.objects


def test_retention_deletes_only_terminal_analyses_before_cutoff(api_environment, monkeypatch):
    client, database, object_store, _config = api_environment
    _patch_store_io(monkeypatch, object_store)
    now = datetime.now(timezone.utc)
    _seed_completed(client, database, object_store, analysis_id="analysis-old", created_at=now - timedelta(days=40))
    _seed_completed(client, database, object_store, analysis_id="analysis-new", created_at=now)
    AnalysisRepository(database).create(owner_id="owner-a", analysis_id="analysis-active", status=AnalysisStatus.PROCESSING,
                                        created_at=now - timedelta(days=50))

    deleted = client.app.state.retention_service.run(cutoff=now - timedelta(days=30))

    assert deleted == ["analysis-old"]
    assert AnalysisRepository(database).get(owner_id="owner-a", analysis_id="analysis-old") is None
    assert AnalysisRepository(database).get(owner_id="owner-a", analysis_id="analysis-new")["status"] == "completed"
    assert AnalysisRepository(database).get(owner_id="owner-a", analysis_id="analysis-active")["status"] == "processing"


def test_openapi_client_is_generated_and_current():
    generator = Path(__file__).resolve().parents[3] / "packages" / "api-client" / "generate.py"
    namespace = runpy.run_path(str(generator), run_name="crowdguard_api_client_generator")
    assert namespace["check_generated"]() is True
    schema = namespace["app"].openapi()
    validation_response = schema["paths"]["/api/v1/analyses/{analysis_id}/start"]["post"]["responses"]["422"]
    assert validation_response["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/ApiError"
