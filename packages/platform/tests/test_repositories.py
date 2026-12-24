"""SQLite repository contracts: owner isolation, CAS transitions, and leases."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from crowdguard_contracts.analysis import AnalysisStatus, ZoneConfigCreate, ZoneDefinition
from crowdguard_contracts.upload import UploadSessionState, UploadStrategy
from crowdguard_platform.db import Database
from crowdguard_platform.repositories import (
    AnalysisRepository,
    ArtifactRepository,
    AuditRepository,
    JobRepository,
    UploadSessionRepository,
    ZoneConfigRepository,
)


@pytest.fixture
def platform_db(tmp_path):
    database = Database(tmp_path / "platform.sqlite3")
    database.initialize()
    return database


def _analysis(repositories, owner_id="owner-a", analysis_id="analysis-a"):
    assert repositories.analyses.create(
        owner_id=owner_id,
        analysis_id=analysis_id,
        status=AnalysisStatus.AWAITING_UPLOAD,
    )


@pytest.fixture
def repositories(platform_db):
    return type(
        "Repositories",
        (),
        {
            "analyses": AnalysisRepository(platform_db),
            "uploads": UploadSessionRepository(platform_db),
            "jobs": JobRepository(platform_db),
            "artifacts": ArtifactRepository(platform_db),
            "audit": AuditRepository(platform_db),
            "zones": ZoneConfigRepository(platform_db),
        },
    )()


def test_concurrent_workers_never_double_claim_a_job(repositories):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    _analysis(repositories)
    repositories.jobs.enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a", job_type="validate_upload",
        created_at=now,
    )

    def claim(worker_id):
        return repositories.jobs.claim_next(
            owner_id="owner-a", worker_id=worker_id, lease_seconds=30, now=now
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(claim, ("worker-1", "worker-2")))

    claimed = [item for item in claims if item is not None]
    assert len(claimed) == 1
    assert claimed[0]["job_id"] == "job-a"
    assert sum(item is None for item in claims) == 1


def test_expired_lease_is_reclaimed_and_attempt_count_increments(repositories):
    first_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    _analysis(repositories)
    repositories.jobs.enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a", job_type="analyze",
        created_at=first_time,
    )
    first = repositories.jobs.claim_next(
        owner_id="owner-a", worker_id="worker-1", lease_seconds=5, now=first_time
    )
    reclaimed = repositories.jobs.claim_next(
        owner_id="owner-a", worker_id="worker-2", lease_seconds=5,
        now=first_time + timedelta(seconds=6),
    )

    assert first["lease_owner"] == "worker-1"
    assert reclaimed["lease_owner"] == "worker-2"
    assert reclaimed["attempts"] == 2


def test_heartbeat_and_release_are_fenced_by_current_lease(repositories):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    _analysis(repositories)
    repositories.jobs.enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a", job_type="analyze",
        created_at=now,
    )
    repositories.jobs.claim_next(owner_id="owner-a", worker_id="worker-1", lease_seconds=30, now=now)

    assert not repositories.jobs.heartbeat(
        owner_id="owner-a", job_id="job-a", worker_id="worker-2", lease_seconds=30, now=now
    )
    assert repositories.jobs.heartbeat(
        owner_id="owner-a", job_id="job-a", worker_id="worker-1", lease_seconds=30, now=now
    )
    assert not repositories.jobs.release(
        owner_id="owner-a", job_id="job-a", worker_id="worker-2", retry=False, now=now
    )
    assert repositories.jobs.release(
        owner_id="owner-a", job_id="job-a", worker_id="worker-1", retry=False, now=now
    )


@pytest.mark.parametrize("lease_expires", [True, False])
def test_terminal_validation_failure_is_visible_on_analysis(repositories, lease_expires):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert repositories.analyses.create(
        owner_id="owner-a", analysis_id="analysis-a", status=AnalysisStatus.VALIDATING
    )
    scope = {"owner_id": "owner-a", "job_id": "job-a"}
    repositories.jobs.enqueue(
        **scope, analysis_id="analysis-a", job_type="validate_upload", max_attempts=1, created_at=now
    )
    repositories.jobs.claim_next(owner_id="owner-a", worker_id="worker-1", lease_seconds=5, now=now)
    if lease_expires:
        assert repositories.jobs.claim_next(
            owner_id="owner-a", worker_id="worker-2", lease_seconds=5, now=now + timedelta(seconds=6)
        ) is None
        code = "WORKER_LEASE_EXPIRED"
    else:
        code = "PROCESSING_FAILED"
        assert repositories.jobs.release(
            **scope, worker_id="worker-1", retry=False, now=now, terminal_status="failed", error={"code": code}
        )
    analysis = repositories.analyses.get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == "failed"
    assert analysis["error"]["code"] == code


def test_analysis_and_upload_state_changes_use_compare_and_set(repositories):
    _analysis(repositories)
    assert not repositories.analyses.transition(
        owner_id="owner-a", analysis_id="analysis-a",
        expected_status=AnalysisStatus.READY, new_status=AnalysisStatus.QUEUED,
    )
    assert repositories.analyses.transition(
        owner_id="owner-a", analysis_id="analysis-a",
        expected_status=AnalysisStatus.AWAITING_UPLOAD, new_status=AnalysisStatus.VALIDATING,
    )

    repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-a", analysis_id="analysis-a",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.MULTIPART,
        part_size=8 * 1024 * 1024, part_count=2,
        expires_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        object_key="uploads/analysis-a/source", s3_upload_id="private-s3-id",
    )
    assert not repositories.uploads.transition(
        owner_id="owner-a", upload_id="upload-a",
        expected_state=UploadSessionState.UPLOADED, new_state=UploadSessionState.COMPLETING,
    )
    assert repositories.uploads.transition(
        owner_id="owner-a", upload_id="upload-a",
        expected_state=UploadSessionState.CREATED, new_state=UploadSessionState.UPLOADING,
        expected_source_sha256="c" * 64,
    )
    assert repositories.uploads.get(owner_id="owner-a", upload_id="upload-a")["expected_source_sha256"] == "c" * 64


def test_quota_counts_and_create_idempotency_are_owner_scoped(repositories):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    _analysis(repositories, "owner-a", "analysis-a")
    _analysis(repositories, "owner-a", "analysis-b")
    _analysis(repositories, "owner-b", "analysis-c")
    assert repositories.analyses.count_active(owner_id="owner-a") == 2

    assert repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-a", analysis_id="analysis-a",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1, expires_at=now + timedelta(hours=1),
        object_key="uploads/analysis-a/source", idempotency_key="request-a", created_at=now,
    )
    assert repositories.uploads.create(
        owner_id="owner-b", upload_id="upload-b", analysis_id="analysis-c",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1, expires_at=now + timedelta(hours=1),
        object_key="uploads/analysis-c/source", idempotency_key="request-a", created_at=now,
    )
    assert not repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-duplicate", analysis_id="analysis-b",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1, expires_at=now + timedelta(hours=1),
        object_key="uploads/analysis-b/source", idempotency_key="request-a", created_at=now,
    )
    assert repositories.uploads.get_by_idempotency_key(owner_id="owner-a", idempotency_key="request-a")["upload_id"] == "upload-a"
    assert repositories.uploads.count_active(owner_id="owner-a") == 1
    assert repositories.uploads.count_active(owner_id="owner-b") == 1


def test_audit_rate_limit_count_uses_owner_event_and_time(repositories):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    repositories.audit.append(
        owner_id="owner-a", event_type="upload.created", actor_id="owner-a",
        target_type="upload", target_id="up-1", details={}, occurred_at=now,
    )
    repositories.audit.append(
        owner_id="owner-a", event_type="analysis.started", actor_id="owner-a",
        target_type="analysis", target_id="an-1", details={}, occurred_at=now,
    )
    repositories.audit.append(
        owner_id="owner-b", event_type="upload.created", actor_id="owner-b",
        target_type="upload", target_id="up-2", details={}, occurred_at=now,
    )
    assert repositories.audit.count_events_since(
        owner_id="owner-a", event_type="upload.created", since=now - timedelta(minutes=1)
    ) == 1
    assert repositories.audit.count_events_since(
        owner_id="owner-b", event_type="upload.created", since=now - timedelta(minutes=1)
    ) == 1


def test_upload_completion_commits_state_job_and_audit_together(repositories):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    _analysis(repositories)
    repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-a", analysis_id="analysis-a",
        state=UploadSessionState.COMPLETING, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1, expires_at=now + timedelta(hours=1),
        object_key="uploads/analysis-a/source", created_at=now,
    )

    assert repositories.uploads.commit_uploaded(
        owner_id="owner-a", upload_id="upload-a", job_id="job-validate-a",
        expected_source_sha256="d" * 64,
        result={"upload_id": "upload-a", "analysis_id": "analysis-a", "state": "uploaded"},
        actor_id="owner-a", now=now,
    )
    assert not repositories.uploads.commit_uploaded(
        owner_id="owner-a", upload_id="upload-a", job_id="duplicate-job",
        expected_source_sha256=None,
        result={"upload_id": "upload-a", "analysis_id": "analysis-a", "state": "uploaded"},
        actor_id="owner-a", now=now,
    )
    assert repositories.uploads.get(owner_id="owner-a", upload_id="upload-a")["state"] == "uploaded"
    assert repositories.analyses.get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "validating"
    assert repositories.jobs.get(owner_id="owner-a", job_id="job-validate-a")["status"] == "queued"
    assert len(repositories.audit.list_for_owner(owner_id="owner-a")) == 1
    assert repositories.jobs.get(owner_id="owner-a", job_id="duplicate-job") is None


def test_every_repository_lookup_is_owner_scoped(repositories):
    _analysis(repositories, "owner-a", "analysis-a")
    _analysis(repositories, "owner-b", "analysis-b")
    repositories.jobs.enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a", job_type="analyze"
    )
    repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-a", analysis_id="analysis-a",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1,
        expires_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        object_key="uploads/analysis-a/source",
    )
    repositories.artifacts.register(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a",
        name="results.json", object_key="analyses/analysis-a/runs/run-a/results.json",
        sha256="a" * 64, size_bytes=10, content_type="application/json",
    )
    repositories.audit.append(
        owner_id="owner-a", event_type="upload.created", actor_id="owner-a",
        target_type="upload", target_id="upload-a", details={"state": "created"},
    )

    assert repositories.analyses.get(owner_id="owner-b", analysis_id="analysis-a") is None
    assert repositories.uploads.get(owner_id="owner-b", upload_id="upload-a") is None
    assert repositories.jobs.get(owner_id="owner-b", job_id="job-a") is None
    assert repositories.artifacts.list_for_analysis(owner_id="owner-b", analysis_id="analysis-a") == []
    assert repositories.audit.list_for_owner(owner_id="owner-b") == []


def test_run_artifacts_and_result_pointer_publish_atomically(repositories):
    _analysis(repositories)
    assert repositories.analyses.transition(
        owner_id="owner-a", analysis_id="analysis-a",
        expected_status=AnalysisStatus.AWAITING_UPLOAD, new_status=AnalysisStatus.PROCESSING,
    )
    artifacts = [
        {
            "name": "results.json",
            "object_key": "analyses/analysis-a/runs/run-a/results.json",
            "sha256": "a" * 64,
            "size_bytes": 20,
            "content_type": "application/json",
        },
        {
            "name": "annotated.mp4",
            "object_key": "analyses/analysis-a/runs/run-a/annotated.mp4",
            "sha256": "b" * 64,
            "size_bytes": 200,
            "content_type": "video/mp4",
        },
    ]
    assert not repositories.artifacts.register_run(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a",
        artifacts=artifacts, expected_analysis_status="ready",
    )
    assert repositories.artifacts.list_for_analysis(owner_id="owner-a", analysis_id="analysis-a") == []
    assert repositories.artifacts.register_run(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a", artifacts=artifacts,
    )
    analysis = repositories.analyses.get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == "completed" and analysis["result_run_id"] == "run-a"
    assert len(repositories.artifacts.list_for_analysis(owner_id="owner-a", analysis_id="analysis-a")) == 2
    assert repositories.artifacts.register_run(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a", artifacts=artifacts,
    )


def test_zone_configs_validate_geometry_capacity_and_duplicate_ids(repositories):
    valid = ZoneConfigCreate(
        name="Main hall",
        camera_id="cam-1",
        zones=[ZoneDefinition(zone_id="main", points=[(0, 0), (1, 0), (1, 1), (0, 1)])],
    )
    response = repositories.zones.create(owner_id="owner-a", config_id="zones-a", config=valid)
    assert response.version == 1
    assert len(response.sha256) == 64
    assert repositories.zones.get(owner_id="owner-b", config_id="zones-a") is None

    with pytest.raises(ValueError, match="self-intersects"):
        ZoneDefinition(zone_id="bowtie", points=[(0, 0), (1, 1), (0, 1), (0.8, 0)])
    with pytest.raises(ValueError, match="normalized"):
        ZoneDefinition(zone_id="out", points=[(-0.1, 0), (1, 0), (1, 1)])
    with pytest.raises(ValueError, match="capacity_source"):
        ZoneDefinition(
            zone_id="capacity", points=[(0, 0), (1, 0), (1, 1)], capacity=25
        )
    with pytest.raises(ValueError, match="unique"):
        ZoneConfigCreate(
            name="Duplicate",
            zones=[
                ZoneDefinition(zone_id="same", points=[(0, 0), (1, 0), (1, 1)]),
                ZoneDefinition(zone_id="same", points=[(0, 0), (0, 1), (1, 1)]),
            ],
        )


def test_old_zone_hash_is_unchanged_and_registered_view_is_versioned(repositories):
    import hashlib
    import json

    config = ZoneConfigCreate(name="Hall", zones=[ZoneDefinition(
        zone_id="A", points=[(0, 0), (1, 0), (1, 1)],
    )])
    legacy = {"name": "Hall", "camera_id": "cam-1", "zones": [config.zones[0].model_dump(mode="json")]}
    raw = json.dumps(legacy, sort_keys=True, separators=(",", ":"))
    first = repositories.zones.create(owner_id="owner-a", config_id="hall", config=config)
    assert first.sha256 == hashlib.sha256(raw.encode()).hexdigest()
    reference = dict(width=1600, height=900, fingerprint="fa" * 32)
    revised = repositories.zones.create(owner_id="owner-a", config_id="hall",
                                        config={**legacy, "camera_reference": reference})
    assert revised.sha256 != first.sha256
    assert repositories.zones.list_for_owner(owner_id="owner-a")[0].camera_reference.model_dump() == reference
    assert repositories.zones.list_for_owner(owner_id="owner-b") == []


def test_zone_config_listing_returns_latest_revision_per_owner(repositories):
    payload = ZoneConfigCreate(
        name="Venue", camera_id="cam-a",
        zones=[ZoneDefinition(zone_id="A", points=[(0, 0), (1, 0), (1, 1), (0, 1)])],
    )
    first = repositories.zones.create(owner_id="owner-a", config_id="zones-a", config=payload)
    second_payload = payload.model_copy(update={"name": "Venue revision two"})
    second = repositories.zones.create(owner_id="owner-a", config_id="zones-a", config=second_payload)
    repositories.zones.create(owner_id="owner-a", config_id="zones-b", config=payload)
    repositories.zones.create(owner_id="owner-b", config_id="zones-private", config=payload)

    listed = repositories.zones.list_for_owner(owner_id="owner-a")

    assert len(listed) == 2
    assert {item.id for item in listed} == {first.id, "zones-b"}
    assert next(item for item in listed if item.id == "zones-a").version == second.version
    assert repositories.zones.list_for_owner(owner_id="owner-a", limit=1, offset=1)[0].id == "zones-b"


def test_analysis_delete_cascades_child_rows_but_preserves_audit(repositories, platform_db):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert repositories.analyses.create(owner_id="owner-a", analysis_id="analysis-a", status=AnalysisStatus.FAILED)
    repositories.uploads.create(
        owner_id="owner-a", upload_id="upload-a", analysis_id="analysis-a",
        state=UploadSessionState.CREATED, strategy=UploadStrategy.SINGLE,
        part_size=1024, part_count=1, expires_at=now + timedelta(hours=1),
        object_key="uploads/analysis-a/source", created_at=now,
    )
    repositories.jobs.enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a", job_type="analyze", created_at=now,
    )
    repositories.audit.append(
        owner_id="owner-a", event_type="analysis.delete", actor_id="owner-a",
        target_type="analysis", target_id="analysis-a", details={}, occurred_at=now,
    )
    assert repositories.analyses.delete(owner_id="owner-a", analysis_id="analysis-a") is True
    assert repositories.analyses.get(owner_id="owner-a", analysis_id="analysis-a") is None
    assert repositories.uploads.get(owner_id="owner-a", upload_id="upload-a") is None
    assert repositories.jobs.get(owner_id="owner-a", job_id="job-a") is None
    with platform_db.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM audit_records WHERE target_id='analysis-a'").fetchone()[0] == 1


def test_expired_analysis_listing_excludes_active_states(repositories):
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    cutoff = datetime(2026, 2, 1, tzinfo=timezone.utc)
    for analysis_id, status in (
        ("completed-old", AnalysisStatus.COMPLETED),
        ("failed-old", AnalysisStatus.FAILED),
        ("active-old", AnalysisStatus.PROCESSING),
    ):
        repositories.analyses.create(owner_id="owner-a", analysis_id=analysis_id, status=status, created_at=old)
    repositories.analyses.create(
        owner_id="owner-a", analysis_id="completed-new", status=AnalysisStatus.COMPLETED, created_at=cutoff
    )

    expired = repositories.analyses.list_expired(cutoff=cutoff)

    assert {(item["owner_id"], item["analysis_id"]) for item in expired} == {
        ("owner-a", "completed-old"), ("owner-a", "failed-old")
    }
