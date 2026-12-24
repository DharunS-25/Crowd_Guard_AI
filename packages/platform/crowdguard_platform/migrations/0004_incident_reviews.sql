CREATE TABLE IF NOT EXISTS incident_reviews (
    analysis_id TEXT NOT NULL REFERENCES analyses(analysis_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    window_index INTEGER NOT NULL CHECK (window_index >= 0),
    revision INTEGER NOT NULL CHECK (revision > 0),
    status TEXT NOT NULL CHECK (status IN ('open', 'follow_up', 'reviewed')),
    note TEXT NOT NULL CHECK (length(note) <= 500),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (analysis_id, run_id, zone_id, window_index)
);
