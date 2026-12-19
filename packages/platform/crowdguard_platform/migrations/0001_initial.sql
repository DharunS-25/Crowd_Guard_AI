CREATE TABLE IF NOT EXISTS owners (
    owner_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analyses (
    analysis_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    stage TEXT,
    progress REAL NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 1),
    source_json TEXT,
    zone_config_id TEXT,
    zone_config_version INTEGER,
    result_run_id TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(owner_id, analysis_id)
);
CREATE INDEX IF NOT EXISTS analyses_owner_created ON analyses(owner_id, created_at DESC);

CREATE TABLE IF NOT EXISTS upload_sessions (
    upload_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    analysis_id TEXT NOT NULL,
    state TEXT NOT NULL,
    strategy TEXT NOT NULL,
    part_size INTEGER NOT NULL CHECK(part_size > 0),
    part_count INTEGER NOT NULL CHECK(part_count > 0),
    expires_at TEXT NOT NULL,
    object_key TEXT NOT NULL,
    s3_upload_id TEXT,
    expected_source_sha256 TEXT,
    idempotency_key TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(owner_id, analysis_id) REFERENCES analyses(owner_id, analysis_id) ON DELETE CASCADE,
    UNIQUE(owner_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS upload_sessions_owner_state ON upload_sessions(owner_id, state);

CREATE TABLE IF NOT EXISTS upload_parts (
    upload_id TEXT NOT NULL REFERENCES upload_sessions(upload_id) ON DELETE CASCADE,
    part_number INTEGER NOT NULL CHECK(part_number BETWEEN 1 AND 10000),
    size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
    etag TEXT NOT NULL,
    checksum_sha256 TEXT,
    PRIMARY KEY(upload_id, part_number)
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    analysis_id TEXT NOT NULL,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    payload_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts > 0),
    available_at TEXT NOT NULL,
    lease_owner TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(owner_id, analysis_id) REFERENCES analyses(owner_id, analysis_id) ON DELETE CASCADE,
    UNIQUE(owner_id, job_id)
);
CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(owner_id, status, available_at, lease_expires_at);

CREATE TABLE IF NOT EXISTS runs (
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    analysis_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY(owner_id, analysis_id, run_id),
    FOREIGN KEY(owner_id, analysis_id) REFERENCES analyses(owner_id, analysis_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    analysis_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    name TEXT NOT NULL,
    object_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    content_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(owner_id, analysis_id) REFERENCES analyses(owner_id, analysis_id) ON DELETE CASCADE,
    UNIQUE(owner_id, analysis_id, run_id, name)
);

CREATE TABLE IF NOT EXISTS zone_configs (
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    config_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    name TEXT NOT NULL,
    camera_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    config_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(owner_id, config_id, version)
);
CREATE INDEX IF NOT EXISTS zone_configs_latest ON zone_configs(owner_id, config_id, version DESC);

CREATE TABLE IF NOT EXISTS audit_records (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id TEXT NOT NULL REFERENCES owners(owner_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    details_json TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_owner_time ON audit_records(owner_id, occurred_at DESC);
