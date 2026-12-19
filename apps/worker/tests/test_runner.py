from datetime import datetime, timezone
import time

from crowdguard_worker.analyze import AnalysisCancelled
from crowdguard_worker.runner import WorkerRunner, build_worker_runner
from tests.fixtures.synthetic import Scenario, write_synthetic_video


def _queued_job(context, *, attempts=3):
    context["analyses"].create(
        owner_id="owner-a", analysis_id="analysis-a", status="validating"
    )
    context["jobs"].enqueue(
        owner_id="owner-a", job_id="job-a", analysis_id="analysis-a",
        job_type="validate_upload", max_attempts=attempts,
        created_at=datetime.now(timezone.utc),
    )


def test_runner_dispatches_handler_and_releases_completed_job(worker_context):
    _queued_job(worker_context)
    seen = []
    runner = WorkerRunner(
        jobs=worker_context["jobs"],
        handlers={"validate_upload": lambda job: seen.append(job["job_id"])},
        lease_seconds=30,
    )

    processed = runner.run_once(owner_id="owner-a", worker_id="worker-a")

    assert processed is True and seen == ["job-a"]
    assert worker_context["jobs"].get(owner_id="owner-a", job_id="job-a")["status"] == "completed"


def test_runner_retries_then_fails_after_max_attempts(worker_context):
    _queued_job(worker_context, attempts=2)
    runner = WorkerRunner(
        jobs=worker_context["jobs"],
        handlers={"validate_upload": lambda _job: (_ for _ in ()).throw(RuntimeError("safe failure"))},
        lease_seconds=30,
        retry_delay_s=0,
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    first = worker_context["jobs"].get(owner_id="owner-a", job_id="job-a")
    assert first["status"] == "queued" and first["attempts"] == 1
    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    final = worker_context["jobs"].get(owner_id="owner-a", job_id="job-a")
    assert final["status"] == "failed" and final["attempts"] == 2


def test_runner_renews_lease_while_handler_is_running(worker_context):
    _queued_job(worker_context)
    runner = WorkerRunner(
        jobs=worker_context["jobs"],
        handlers={"validate_upload": lambda _job: time.sleep(1.0)},
        lease_seconds=0.6,
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    job = worker_context["jobs"].get(owner_id="owner-a", job_id="job-a")
    assert job["status"] == "completed", job
    assert job["heartbeat_at"] is not None
    assert job["heartbeat_at"] > job["created_at"]


def test_runner_marks_cancelled_handler_terminal_without_retry(worker_context):
    _queued_job(worker_context)

    def cancelled(_job):
        raise AnalysisCancelled("analysis was cancelled")

    runner = WorkerRunner(
        jobs=worker_context["jobs"],
        handlers={"validate_upload": cancelled},
        lease_seconds=30,
        retry_delay_s=0,
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    job = worker_context["jobs"].get(owner_id="owner-a", job_id="job-a")
    assert job["status"] == "cancelled" and job["attempts"] == 1
    assert job["error"] is None


def test_analysis_retry_gets_new_run_id_and_cleans_abandoned_prefix(worker_context):
    context = worker_context
    context["analyses"].create(owner_id="owner-a", analysis_id="analysis-a", status="processing")
    context["jobs"].enqueue(
        owner_id="owner-a", job_id="analysis-job", analysis_id="analysis-a",
        job_type="analyze", max_attempts=2, created_at=datetime.now(timezone.utc),
    )
    seen_run_ids = []

    def handler(job):
        run_id = job["run_id"]
        seen_run_ids.append(run_id)
        prefix = f"analyses/analysis-a/runs/{run_id}/"
        if len(seen_run_ids) == 1:
            context["object_store"].objects[prefix + "partial.bin"] = b"orphaned output"
            raise RuntimeError("simulate worker interruption")
        context["object_store"].objects[prefix + "complete.bin"] = b"complete output"

    runner = WorkerRunner(
        jobs=context["jobs"],
        handlers={"analyze": handler},
        object_store=context["object_store"],
        lease_seconds=30,
        retry_delay_s=0,
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True
    assert len(seen_run_ids) == 2 and seen_run_ids[0] != seen_run_ids[1]
    old_prefix = f"analyses/analysis-a/runs/{seen_run_ids[0]}/"
    assert old_prefix in context["object_store"].deleted_prefixes
    assert old_prefix + "partial.bin" not in context["object_store"].objects
    assert context["jobs"].get(owner_id="owner-a", job_id="analysis-job")["status"] == "completed"


def test_configured_worker_validates_upload_job_and_publishes_preview(worker_context, seed_upload, tmp_path):
    context = worker_context
    video = write_synthetic_video(tmp_path / "upload.mp4", Scenario(n_frames=12, fps=10.0))
    seed_upload(context, source_bytes=video.read_bytes())
    context["jobs"].enqueue(
        owner_id="owner-a", job_id="validate-job", analysis_id="analysis-a",
        job_type="validate_upload", payload={"upload_id": "upload-a"},
        created_at=datetime.now(timezone.utc),
    )
    runner = build_worker_runner(
        database=context["database"], object_store=context["object_store"],
        temp_root=context["temp_root"], detector_factory=lambda: object(),
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True

    assert context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "ready"
    assert context["jobs"].get(owner_id="owner-a", job_id="validate-job")["status"] == "completed"
    assert "analyses/analysis-a/preview.jpg" in context["object_store"].objects


def test_configured_worker_moves_queued_analysis_to_processing(worker_context, monkeypatch):
    context = worker_context
    context["analyses"].create(owner_id="owner-a", analysis_id="analysis-a", status="queued")
    context["jobs"].enqueue(
        owner_id="owner-a", job_id="analysis-job", analysis_id="analysis-a",
        job_type="analyze", payload={"zone_config_id": "zones-a", "zone_config_version": 1},
        created_at=datetime.now(timezone.utc),
    )
    observed = {}

    def fake_analysis(**kwargs):
        observed["analysis_status"] = context["analyses"].get(
            owner_id="owner-a", analysis_id="analysis-a"
        )["status"]
        observed.update(kwargs)

    monkeypatch.setattr("crowdguard_worker.analyze.run_analysis", fake_analysis)
    runner = build_worker_runner(
        database=context["database"], object_store=context["object_store"],
        temp_root=context["temp_root"], detector_factory=lambda: "fake-detector",
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True

    assert observed["analysis_status"] == "processing"
    assert observed["detector"] == "fake-detector"
    assert observed["zone_config_id"] == "zones-a"
    assert observed["zone_config_version"] == 1
    assert context["jobs"].get(owner_id="owner-a", job_id="analysis-job")["status"] == "completed"


def test_configured_worker_does_not_retry_terminal_upload_rejection(worker_context, seed_upload):
    context = worker_context
    seed_upload(context, source_bytes=b"not a video")
    context["jobs"].enqueue(
        owner_id="owner-a", job_id="validate-job", analysis_id="analysis-a",
        job_type="validate_upload", payload={"upload_id": "upload-a"},
        created_at=datetime.now(timezone.utc),
    )
    runner = build_worker_runner(
        database=context["database"], object_store=context["object_store"],
        temp_root=context["temp_root"], detector_factory=lambda: object(), retry_delay_s=0,
    )

    assert runner.run_once(owner_id="owner-a", worker_id="worker-a") is True

    job = context["jobs"].get(owner_id="owner-a", job_id="validate-job")
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"] == {"code": "UPLOAD_REJECTED_CORRUPT"}
    assert context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "failed"
    assert context["uploads"].get(owner_id="owner-a", upload_id="upload-a")["state"] == "failed"


def test_two_workers_claim_distinct_analyses_concurrently(worker_context):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    jobs = worker_context["jobs"]
    for key in ("a", "b"):
        worker_context["analyses"].create(owner_id="owner-a", analysis_id=key, status="queued")
        jobs.enqueue(owner_id="owner-a", job_id=key, analysis_id=key, job_type="analyze",
                     max_attempts=2, created_at=datetime.now(timezone.utc))
    overlap = Barrier(2)
    seen = []

    def analyze(job):
        seen.append((job["analysis_id"], job["run_id"]))
        overlap.wait(timeout=10)

    def run(worker):
        runner = WorkerRunner(jobs=jobs, handlers={"analyze": analyze}, object_store=worker_context["object_store"])
        return runner.run_once(owner_id="owner-a", worker_id=worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, ["one", "two"])) == [True, True]
    assert {key for key, _ in seen} == {"a", "b"}
    assert len({attempt for _, attempt in seen}) == 2
    for key in ("a", "b"):
        job = jobs.get(owner_id="owner-a", job_id=key)
        assert job["status"] == "completed" and job["attempts"] == 1


def test_launcher_bounds_parallelism_and_isolates_worker_ids():
    import pytest
    from scripts.dev import worker_environments

    config = {"CROWDGUARD_WORKER_ID": "local", "CROWDGUARD_TORCH_THREADS": "8"}
    workers = dict(worker_environments(config, 8))
    assert set(workers) == {"worker", "worker-2"}
    assert {env["CROWDGUARD_WORKER_ID"] for env in workers.values()} == {"local-1", "local-2"}
    assert all(env["CROWDGUARD_TORCH_THREADS"] == "3" for env in workers.values())
    assert dict(worker_environments(config, 4)) == {"worker": config}
    for invalid in ("0", "5", "abc"):
        with pytest.raises(ValueError):
            list(worker_environments({"CROWDGUARD_WORKER_COUNT": invalid}, 12))
