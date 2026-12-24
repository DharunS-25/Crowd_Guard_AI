CREATE TABLE IF NOT EXISTS live_snapshots (
    analysis_id TEXT PRIMARY KEY REFERENCES analyses(analysis_id) ON DELETE CASCADE,
    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS clear_live_snapshot AFTER UPDATE OF status ON analyses
WHEN NEW.status != 'processing'
BEGIN
    DELETE FROM live_snapshots WHERE analysis_id = NEW.analysis_id;
END;
CREATE TRIGGER IF NOT EXISTS reset_live_snapshot AFTER UPDATE OF status, attempts ON jobs
WHEN NEW.status != 'running' OR NEW.attempts != OLD.attempts
BEGIN
    DELETE FROM live_snapshots WHERE job_id = NEW.job_id;
END;
