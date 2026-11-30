-- 003_owner_aware_versions.sql
-- ADR-044 D1: Owner-scoped deduplication and version isolation.
-- Multiple owners uploading the exact same document (same SHA256) do not collide.
-- Replaces global (sha256, track) uniqueness with (owner, sha256, track).
-- Idempotent and safe to run on existing production/development databases.

ALTER TABLE version_registry DROP CONSTRAINT IF EXISTS version_registry_sha256_track_key;
CREATE UNIQUE INDEX IF NOT EXISTS idx_version_registry_owner_sha256_track ON version_registry (owner, sha256, track);
