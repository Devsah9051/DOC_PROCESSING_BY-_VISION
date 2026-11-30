-- 001_ocr_health.sql
-- OCR health tracking for the Phase 1 pipeline. Applied via scripts/init_db.py
-- or manually: psql "$DATABASE_URL" -f scripts/migrations/001_ocr_health.sql
-- Idempotent (safe to re-run).

CREATE TABLE IF NOT EXISTS ocr_health (
    id              SERIAL PRIMARY KEY,
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ready           BOOLEAN     NOT NULL,
    model_loaded    BOOLEAN     NOT NULL,
    circuit_state   TEXT        NOT NULL,
    total_calls     INTEGER     NOT NULL DEFAULT 0,
    total_failures  INTEGER     NOT NULL DEFAULT 0,
    model_version   TEXT
);

CREATE INDEX IF NOT EXISTS idx_ocr_health_checked_at ON ocr_health (checked_at DESC);