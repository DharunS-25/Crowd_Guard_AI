CREATE TABLE IF NOT EXISTS worker_status (
 owner_id TEXT NOT NULL,
 worker_id TEXT NOT NULL,
 heartbeat_at REAL NOT NULL,
 validation_ready INTEGER NOT NULL,
 analysis_ready INTEGER NOT NULL,
 PRIMARY KEY(owner_id, worker_id)
);
