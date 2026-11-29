-- ADR-039 P3-17: job results survive restarts (additive)
CREATE TABLE IF NOT EXISTS job_results (
    job_id TEXT PRIMARY KEY,
    upload_id TEXT,
    sha256 TEXT,
    status TEXT NOT NULL,
    output_json TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
