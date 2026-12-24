"""Keep one preview per active analysis. Fence writes by current job attempt."""
from ._common import json_dump, json_load, timestamp


class MonitorRepository:
    def __init__(self, database):
        self.database = database

    def publish(self, job, snapshot):
        payload = json_dump(snapshot.model_dump(mode="json"))
        with self.database.transaction() as db:
            db.execute("""INSERT OR REPLACE INTO live_snapshots
                SELECT a.analysis_id, j.job_id, j.attempts, ?
                FROM jobs j JOIN analyses a ON a.analysis_id=j.analysis_id AND a.owner_id=j.owner_id
                WHERE j.owner_id=? AND j.analysis_id=? AND j.job_id=? AND j.attempts=?
                  AND j.lease_owner=? AND j.lease_expires_at>? AND j.status='running'
                  AND a.status='processing' AND j.job_type='analyze'""",
                (payload, job["owner_id"], job["analysis_id"], job["job_id"],
                 job["attempts"], job["lease_owner"], timestamp()))

    def read(self, owner_id):
        with self.database.connect() as db:
            rows = db.execute("""SELECT a.analysis_id, a.source_json, a.stage, a.progress,
                     j.job_id, s.snapshot_json
                FROM analyses a
                LEFT JOIN jobs j ON j.analysis_id=a.analysis_id AND j.owner_id=a.owner_id
                  AND j.job_type='analyze' AND j.status='running' AND j.lease_expires_at>?
                LEFT JOIN live_snapshots s ON s.job_id=j.job_id AND s.attempt=j.attempts
                WHERE a.owner_id=? AND a.status='processing'
                ORDER BY j.job_id IS NULL, a.created_at, a.analysis_id LIMIT 4""",
                (timestamp(), owner_id)).fetchall()
            queued = db.execute("SELECT count(*) FROM analyses WHERE owner_id=? AND status='queued'",
                                (owner_id,)).fetchone()[0]
        return dict(queued=queued, jobs=[
            dict(analysis_id=r["analysis_id"],
                 display_name=(json_load(r["source_json"]) or {}).get("display_name") or r["analysis_id"],
                 stage=r["stage"] or "processing", progress=r["progress"] or 0,
                 lease_active=r["job_id"] is not None, snapshot=json_load(r["snapshot_json"]))
            for r in rows])
