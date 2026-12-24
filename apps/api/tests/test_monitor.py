from crowdguard_contracts.monitor import LiveSnapshot
from crowdguard_platform.repositories import JobRepository, AnalysisRepository
from crowdguard_platform.repositories.monitor import MonitorRepository


def test_monitor_is_owner_and_attempt_scoped_and_clears_on_cancel(api_environment):
    client, db, _, _ = api_environment
    jobs, analyses, monitor = JobRepository(db), AnalysisRepository(db), MonitorRepository(db)
    url = "/api/v1/monitor"
    assert client.get(url).status_code == 401
    for key in ["a", "b"]:
        analyses.create(owner_id="one", analysis_id=key, status="processing")
        jobs.enqueue(owner_id="one", job_id=key, analysis_id=key, job_type="analyze")
        job = jobs.claim_next(owner_id="one", worker_id=key, lease_seconds=45)
        snapshot = LiveSnapshot(run_id=key, policy="fixture", frame_s=0, window_end_s=None,
                                jpeg="abc", zones=[], events=[])
        monitor.publish(job, snapshot)
        monitor.publish(dict(job, attempts=0), snapshot.model_copy(update={"run_id": "stale"}))
    analyses.create(owner_id="one", analysis_id="c", status="queued")
    assert client.get(url, headers={"X-Owner-ID": "two"}).json() == {"queued": 0, "jobs": []}
    response = client.get(url, headers={"X-Owner-ID": "one"})
    assert "no-store" in response.headers["cache-control"]
    assert response.json()["queued"] == 1
    assert {r["snapshot"]["run_id"] for r in response.json()["jobs"]} == {"a", "b"}
    assert all(r["snapshot"]["server_time_ms"] > 0 for r in response.json()["jobs"])
    analyses.transition(owner_id="one", analysis_id="a", expected_status="processing", new_status="cancelled")
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM live_snapshots").fetchone()[0] == 1
        conn.execute("UPDATE jobs SET lease_expires_at='2000-01-01' WHERE job_id='b'")
    assert monitor.read("one")["jobs"][0]["snapshot"] is None
