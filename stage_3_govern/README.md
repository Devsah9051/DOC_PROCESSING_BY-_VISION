# Stage 3: Govern

Pre-gate and post-gate governance decisions.

## Responsibilities
- Pre-gate: idempotency key, epoch fencing, state watcher, cache check
- Post-gate: universal injection scan, suspicion rating, file state
- Suspicion rating: weighted sum of finding severities (capped per rule)
- Final risk tier: CLEAN / REVIEW / QUARANTINE
- Parse status: PARSED / PARSED_WITH_WARNINGS / PARTIAL / PARSE_FAILED / REVIEW_HOLD
- Single audit write: `db.audit_insert()` writes through append-only log (no duplicate `append_log` call)
- Per-finding evidence: each finding carries rule_id, evidence text, severity, and matched strings

## Entry Points
- `govern_pre(upload_id, sha256, config, scan_findings=None)` → dict
- `govern_post(upload_id, sha256, verdict, quarantine_payload=None, scan_findings=None, cdr_applied=False)` → dict
- `compute_suspicion(findings)` → tuple[float, str, list[str]] (total, tier, rule_ids)

## Spec Coverage
See `checkpoints/stage3_govern.md` for full spec gap analysis.

## Known Stubs
- `latest_version_ok()` — **RESOLVED** (ADR-029): `VersionCheckService` with HTTP adapter
- `job_open_ok()` — **RESOLVED** (ADR-029): `JobOpenCheckService` with HTTP adapter

## External Services (ADR-029)
- `VersionCheckService` — epoch fencing (SUPERSEDED rejection)
- `JobOpenCheckService` — state watcher (ARCHIVED_INACTIVE detection)
- `NearDuplicateService` — near-duplicate check (NEAR_DUPLICATE finding)
- All services have HTTP adapters with circuit breaker (3 failures → 60s open, fail-open)
- All services default to disabled (Null adapters with permissive defaults)
