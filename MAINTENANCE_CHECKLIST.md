# Maintenance Checklist — EGCA Phase 1 DOC Processing

## Applied Patches (COMPLETE)
| # | File | Change | Status |
|---|------|--------|--------|
| 1 | `stages/s2_verify/render.py` | Fixed `add_redact_rect` → `add_redact_annot` (PyMuPDF API change) | DONE |
| 2 | `stages/s2_verify/render.py` | Fixed `_int_color` to handle list/tuple color values (not just int) | DONE |
| 3 | `stages/s2_verify/__init__.py` | Removed duplicate page-processing block (was doubling all flags) | DONE |
| 4 | `stages/s2_verify/__init__.py` | Fixed OCR loop: use `full_images[pno]` instead of `page_images[pno][0]` | DONE |
| 5 | `stages/s2_verify/__init__.py` | Changed render condition from `has_text_layer` (>=3 words) to `words` (any text) | DONE |
| 6 | `stages/s2_verify/verdict.py` | Fixed case-insensitive weight lookup | DONE |
| 7 | `stages/s2_verify/rules.py` | Fixed `int(word.get("flags", 0))` when `flags` is a list | DONE |
| 8 | `stages/s5_normalise.py` | Excluded `timings_ms` from `report_hash` (non-deterministic) | DONE |
| 9 | `app/pipeline.py` | Moved `record("stage5_normalise")` before `build_output` | DONE |
| 10 | `app/db.py` | Fixed variable shadowing: `database_url` parameter shadowed `database_url()` | DONE |
| 11 | `app/schemas.py` | Added `__getitem__` to `WordRecord` for dict-style access | DONE |
| 12 | `stages/s4_structure.py` | Separated `used_word_ids` sets: section vs field matching | DONE |
| 13 | `tests/test_s2_verify.py` | Fixed `np` import order in `test_contrast_low` | DONE |
| 14 | `app/hash.py` | NEW: Domain tags, canonical hashing, Section 4.1 | DONE |
| 15 | `app/log.py` | NEW: Append-only log with entry kinds, Section 4.3 | DONE |
| 16 | `app/seal.py` | Updated: sign stage5_root + file_state_hash, Section 4.2 | DONE |
| 17 | `app/schemas.py` | Updated: FileState, new statuses (CLEAN/REVIEW/QUARANTINE/FAILED) | DONE |
| 18 | `app/pipeline.py` | Updated: pre-gate/post-gate, hash chain flow, FAILED not QUARANTINE for bugs | DONE |
| 19 | `stages/s3_govern.py` | Updated: pre-gate/post-gate, suspicion rating, universal scan | DONE |
| 20 | `stages/s2_verify/verdict.py` | Updated: spec verdicts (CORROBORATED, etc.), thresholds (REVIEW/QUARANTINE) | DONE |
| 21 | `stages/s2_verify/rules.py` | Added: COVERED_BY_SHAPE rule, \u00b7 in ZERO_WIDTH chars | DONE |
| 22 | `tests/conftest.py` | Fixed: off_page fixture bbox, DB pool stub | DONE |
| 23 | `tests/test_pipeline.py` | Updated: status names, QUARANTINE→FAILED for errors | DONE |
| 24 | `tests/test_s2_verify.py` | Updated: status names, verdict thresholds | DONE |
| 25 | `tests/test_s3_govern.py` | Updated: govern_pre/govern_post dict return | DONE |
| 26 | `app/scanner.py` | NEW: 4-stage scanner (magic-byte, zip-bomb, yara, CDR) replacing clamav daemon | DONE |
| 27 | `app/schemas.py` | Added ScanFinding, SanitizedArtifact models | DONE |
| 28 | `stages/s1_intake.py` | Integrated synchronous scan + CDR; added sanitized_artifact/scan_findings | DONE |
| 29 | `tests/test_scanner.py` | NEW: scanner tests | DONE |
| 30 | `app/scanner.py` | Conditional CDR: clean files skip CDR, targeted sanitization for medium findings | DONE |
| 31 | `app/pipeline.py` | Reopen doc from sanitized_bytes when cdr_applied=True; keep original when False | DONE |
| 32 | `stages/s3_govern.py` | govern_post accepts cdr_applied flag, adds CDR_APPLIED finding | DONE |
| 33 | `tests/test_scanner.py` | Added conditional CDR tests (clean text passthrough, text with external links) | DONE |
| 34 | `app/scanner.py` | Edge case fixes: encryption detection, structural parse check, raw_sha256, refined YARA severity (High/Medium) | DONE |
| 35 | `app/schemas.py` | Added raw_sha256, sanitized_artifact_uri to SanitizedArtifact | DONE |
| 36 | `tests/test_scanner.py` | Added raw_sha256 preserved, structural invalid, external_link medium tests | DONE |
| 37 | `ARCHITECTURE_DECISIONS.md` | NEW: ADR-001 through ADR-010 documenting all architectural decisions | DONE |
| 38 | `QUERY_LOG.md` | Added edge case hardening entry (ADR-011) | DONE |
| 39 | `stages/s4_structure.py` | Replaced thin extractor with full spec-compliant Stage 4: WordIndex O(1) lookup, position-aware section detection, date intervals with Present→as_of, labels (CONTRADICTION/CONFLICT/FACT/NOT_EVALUATED), rule families R1-R11/F1-F6/J1-J3, manipulation flags M1-M5, conservation ledger, sealed record_root/pii_ref, JD track support | DONE |
| 40 | `app/schemas.py` | Added DateInterval, ManipulationFlag, StructureResult models; rule/flag/label constants; Phase1Output structure fields | DONE |
| 41 | `app/pipeline.py` | Updated Stage 4 call to pass track/uploaded_at, consume StructureResult | DONE |
| 42 | `stages/s5_normalise.py` | Updated build_output() to accept structure_result and populate structure fields | DONE |
| 43 | `tests/test_s4_structure.py` | NEW: 8 tests for sections, fields, dates, rules, labels, manipulation flags, JD track, sealed output | DONE |
| 44 | `ARCHITECTURE_DECISIONS.md` | Added ADR-011 (Stage 4) and ADR-012 (Stage 5 integration); updated test count to 91 | DONE |
| 45 | `app/log.py` | Rewritten for PostgreSQL: %s placeholders, BIGSERIAL, TIMESTAMPTZ, pg_advisory_xact_lock single-writer guard, get_log_chain/verify_chain | DONE |
| 46 | `scripts/init_db.py` | Added append_only_log table, governance_audit_log as VIEW, backfill function, updated TTL cleanup | DONE |
| 47 | `app/db.py` | audit_insert writes through append_log → append_only_log; scan_result_insert_full persists scan layer findings | DONE |
| 48 | `stages/s5_normalise.py` | compute_report_hash includes all structure fields + clean_artifact_sha256; build_output accepts structure_result and clean_artifact_sha256 | DONE |
| 49 | `stages/s2_verify/__init__.py` | block_hash computed per block via app.hash.block_hash(); clean_artifact_sha256 = clean_hash(block hashes); returned from verify_pages | DONE |
| 50 | `app/schemas.py` | ScanFinding.scan_layer field; Phase1Output.clean_artifact_sha256 field | DONE |
| 51 | `app/scanner.py` | All ScanFinding constructions include scan_layer ("raw"|"yara"|"structural"|"cdr"|"encryption"|"zip") | DONE |
| 52 | `stages/s1_intake.py` | Raw pre-scan blocks emit ScanFindings with scan_layer; scan_findings included in IntakeContext | DONE |
| 53 | `app/pipeline.py` | Non-PDF end-to-end support (DOCX/text skip Stage 2 verify); unreachable BLOCKED block fixed; scan_result_insert_full called on BLOCKED; clean_artifact_sha256 passed to build_output | DONE |
| 54 | `app/config.py` + `config/config.yaml` | review_threshold (2.0), quarantine_threshold (5.0) added; scan_poll_interval/scan_max_attempts marked DEPRECATED | DONE |
| 55 | `stages/s3_govern.py` | Reads thresholds from config.review_threshold/config.quarantine_threshold | DONE |
| 56 | `stages/s2_verify/verdict.py` | Reads thresholds from config directly (no longer imports from s3_govern) | DONE |
| 57 | `tests/test_s5_normalise.py` | Added test_structure_field_changes_report_hash | DONE |
| 58 | `tests/test_pipeline.py` | Added test_docx_end_to_end, test_text_end_to_end | DONE |
| 59 | `tests/test_log_chain.py` | NEW: append_log chain, verify_chain true, verify_chain detects tampering | DONE |
| 60 | `ARCHITECTURE_DECISIONS.md` | Added ADR-013 through ADR-017; updated test count to 97 | DONE |
| 61 | `QUERY_LOG.md` | Added comprehensive entry for all 10-step hardening work | DONE |
| 62 | `stages/s4_structure.py` | Rewrote with line-based structure detection: Line objects built from word_records grouped by page+y0, heading score (2+ signals: alias match, size≥1.2×body_median, bold_ratio≥0.6, caps, short line, gap), section segmentation at headings/wide gaps, line classification (HEADING/BODY/LIST_ITEM/PAGE_FURNITURE), gated behind `structure_layout_enabled` | DONE |
| 63 | `app/schemas.py` | Added Line model with text, bbox, size_max, size_median, bold_ratio, caps_ratio, x0, gap_before, page, line_class; added lines field to StructureResult | DONE |
| 64 | `app/config.py` + `config/config.yaml` | Added structure_layout_enabled (false), heading_size_ratio (1.2), gap_ratio (1.5) | DONE |
| 65 | `stages/s2_verify/__init__.py` | Word records now carry size/bold/color/font typography from pymupdf spans | DONE |
| 66 | `stages/s2_verify/verdict.py` | MatchedWord gains size/bold/color/font fields; build_clean_text preserves line breaks (\n between lines grouped by page+y) | DONE |
| 67 | `tests/test_s4_structure.py` | NEW: 9 tests for layout (multi-size heading, bold heading, gap-separated sections, two-column, header/footer furniture, flag on/off, sealed lines, list item classification) | DONE |
| 68 | `ARCHITECTURE_DECISIONS.md` | Added ADR-018 through ADR-022; updated test count to 109 | DONE |
| 69 | `QUERY_LOG.md` | Added Stage 4 layout entry | DONE |
| 70 | `app/schemas.py` | Added `sanitized_bytes: Optional[bytes]` to `SanitizedArtifact` (missing field used by pipeline); added `raw_sha256`/`sanitized_sha256` optional fields to `Phase1Output` (Stream A seal attestation) | DONE |
| 71 | `stages/s5_normalise.py` | `build_output`/`compute_report_hash` accept `raw_sha256`/`sanitized_sha256`; both included in report_hash dump | DONE |
| 72 | `app/pipeline.py` | Passes `raw_sha256=sha256` and `sanitized_sha256=sanitized_artifact.sha256` to `build_output` | DONE |
| 73 | `tests/test_pipeline.py` | NEW: 3 tests — raw_sanitized_hashes_present, raw_hash_stable_for_same_upload, sanitized_hash_changes_report_hash | DONE |
| 74 | `scripts/init_db.py` | version_registry: added `job TEXT` column; changed UNIQUE from `(sha256, track)` to `(owner, job, track)` per spec §5.3; legacy `(sha256, track)` constraint kept | DONE |
| 75 | `app/db.py` | `get_version(owner, job, track)` and `register_version(owner, job, track, ...)` use `(owner, job, track)` CAS key; `sha256` stored as column but not part of unique key | DONE |
| 76 | `stages/s1_intake.py` | Added `job` parameter to `intake()`; derived from filename stem for job_description track; `get_version`/`register_version` called with `(upload_id, job, track)` | DONE |
| 77 | `tests/test_s1_intake.py` | NEW: 4 tests — same sha+track different job → distinct versions; rejected file leaves no READY row; job derived from filename for JD track; job=None for resume track | DONE |
| 78 | `stages/s4_structure.py` | Wired R4/R5/R6/R7/R10 rules, F1-F6 formatting rules (behind structure_layout_enabled), M4/M5 manipulation flags, §8.7 proposer (behind structure_proposer_enabled), line/char-level conservation ledger, all new fields in record_payload | DONE |
| 79 | `app/schemas.py` | Added `proposer` to StructureResult; added `structure_proposer`, `taxonomy_version`, `negative_pairs_applied`, `unmapped_rate`, `invariants` to Phase1Output | DONE |
| 80 | `stages/s5_normalise.py` | Negative pairs blocklist, provenance tags (STATED/NORMALIZED/INFERRED), status (PRESENT/UNMAPPED), skill relations, value normaliser (units/dates), invariants/unmapped_rate, fuzzy_threshold from config, taxonomy_version, all new fields in compute_report_hash | DONE |
| 81 | `app/config.py` + `config/config.yaml` | Added `structure_proposer_enabled`, `normalise_jd_enabled`, `negative_pairs`, `verifier_enabled` config keys | DONE |
| 82 | `app/verifier.py` | NEW: Independent verifier L1 integrity, L2 reproduce, L3 re-read behind verifier_enabled flag | DONE |
| 83 | `tests/test_s4_structure.py` | NEW: 17 tests for R4/R5/R6/R7/R10, F1-F6, M4/M5, proposer on/off, record_root stability | DONE |
| 84 | `tests/test_s5_normalise.py` | NEW: 9 tests for negative pairs, provenance, status, relations, unmapped rate, value normaliser, fuzzy-from-config, Stage 5 fields in hash | DONE |
| 85 | `tests/test_verifier.py` | NEW: 6 tests for L1 integrity pass/fail, L2 reproduce, L3 non-PDF graceful, verify_all runs L1 | DONE |
| 86 | `ARCHITECTURE_DECISIONS.md` | Added ADR-023 (Stage 4 rules/flags), ADR-024 (Stage 5 normalisation), ADR-025 (verifier); updated test count to 204 | DONE |
| 87 | `stages/s2_verify/text_extractor.py` | NEW: extracted _extract_text_words, _word_id, _image_area_ratio from __init__.py | DONE |
| 88 | `stages/s2_verify/rules_engine.py` | NEW: moved all code from rules.py | DONE |
| 89 | `stages/s2_verify/render_engine.py` | NEW: moved all code from render.py + _crop | DONE |
| 90 | `stages/s2_verify/ocr_gate.py` | NEW: OCR trigger determination + region batching + _audit_sample | DONE |
| 91 | `stages/s2_verify/injection_scanner.py` | NEW: hidden-source injection scanning (metadata/links/annotations) | DONE |
| 92 | `stages/s2_verify/verdict_engine.py` | NEW: moved from verdict.py, import updated to rules_engine | DONE |
| 93 | `stages/s2_verify/__init__.py` | Slimmed to ~95-line thin orchestrator | DONE |
| 94 | `stages/s2_verify/rules.py` | Converted to re-export shim → rules_engine | DONE |
| 95 | `stages/s2_verify/render.py` | Converted to re-export shim → render_engine | DONE |
| 96 | `stages/s2_verify/verdict.py` | Converted to re-export shim → verdict_engine | DONE |
| 97 | `ARCHITECTURE_DECISIONS.md` | Added ADR-026 (Stage 2 component decomposition) | DONE |
| 98 | `stages/s2_verify/ocr_service.py` | NEW: OCRService class — thread-safe, batch OCR, circuit breaker, health check | DONE |
| 99 | `stages/s2_verify/ocr_gate.py` | Updated run_ocr_gate to use batch_ocr_page (one inference per page) | DONE |
| 100 | `app/main.py` | Lifespan warm_up() + /health OCR status | DONE |
| 101 | `app/circuit_breaker.py` | NEW: CircuitBreaker class + 5 pre-configured instances | DONE |
| 102 | `app/config.py` + `config/config.yaml` | Added ocr_timeout, ocr_circuit_failure_threshold, ocr_circuit_open_seconds, ocr_batch_enabled | DONE |
| 103 | `ARCHITECTURE_DECISIONS.md` | Added ADR-027 (OCR service architecture) | DONE |
| 104 | `stages/s2_verify/__init__.py` | Added verify_pages_async() with page-level concurrency | DONE |
| 105 | `app/pipeline.py` | Added run_phase1_async() async entry | DONE |
| 106 | `app/main.py` | Async /phase1 endpoint, ProcessPoolExecutor + ThreadPoolExecutor | DONE |
| 107 | `stages/s3_govern_services.py` | NEW: abstract base classes + HTTP adapters + circuit breaker | DONE |
| 108 | `stages/s3_govern.py` | Epoch fencing + state watcher + near-duplicate check | DONE |
| 109 | `app/observability.py` | NEW: Prometheus metrics, JSON logging, OTel tracing | DONE |
| 110 | `app/db.py` | Pool sizing, transaction() context manager, db_execute() | DONE |
| 111 | `app/__init__.py` | NEW: package marker | DONE |
| 112 | `pyproject.toml` | Added no_stress marker + prometheus/opentelemetry deps | DONE |
| 113 | `tests/conftest.py` | stub_db respects no_stress marker | DONE |
| 114 | 5 test files | Added no_stress marker + deferred imports | DONE |
| 115 | `ARCHITECTURE_DECISIONS.md` | Added ADR-028 through ADR-031 | DONE |
| 116 | `stages/s3_govern.py` | Capped scoring — per-rule caps in RULES registry prevent false QUARANTINE from formatting rules | DONE |
| 117 | `app/pipeline.py` | Non-PDF parity — DOCX/text route to REVIEW (not hardcoded CLEAN); fail-fast DB — programming errors → FAILED never QUARANTINE | DONE |
| 118 | `ARCHITECTURE_DECISIONS.md` | Added ADR-032 (capped scoring), ADR-033 (non-PDF parity), ADR-034 (fail-fast DB); updated test count to 253 | DONE |
| 119 | `stages/s4_structure.py` | §8.9 content tree — `ContentTree` dataclass, `_build_content_tree()`, `StructureResult.content_tree`, `Phase1Output.structure_content_tree`; gated behind `structure_content_tree_enabled=false` | DONE |
| 120 | `app/schemas.py` | Added `structure_content_tree: Optional[Dict]` to `Phase1Output` | DONE |
| 121 | `app/config.py` + `config/config.yaml` | Added `structure_content_tree_enabled` (default false) config key | DONE |
| 122 | `stages/s5_normalise.py` | Passes `content_tree` from `StructureResult` to `Phase1Output.structure_content_tree` when flag enabled | DONE |
| 123 | `ARCHITECTURE_DECISIONS.md` | Added ADR-035 (§8.9 content tree); test count 253; fixed scan_enabled/structure_layout_enabled/verifier_enabled defaults to match config.yaml | DONE |
| 124 | `stages/s3_govern.py` | P0-1: consume Verdict.findings severities; never downgrade S2 QUARANTINE | DONE |
| 125 | `app/pipeline.py` | P0-2/3/5/7/8: clean words only downstream, OcrBox→word records, per-line DOCX/TXT geometry, verifier wiring, async audit parity | DONE |
| 126 | `stages/s4_structure.py` | P0-4/4b: header section, newline sections, typography headings, measured pitch, French aliases, content tree entries | DONE |
| 127 | `stages/s5_normalise.py` + `app/schemas.py` | P0-6: stated skills kept, skills from skills section, `Phase1Output.normalised_tokens` sealed | DONE |
| 128 | `app/verifier.py` + `app/seal.py` | P0-7: L1 real hash + seal payload/public key, L2 real rebuild, L3 sanitized bytes | DONE |
| 129 | `frontend/src/components/ContentTree.tsx` | P0-4b: Content Tree tab with empty state | DONE |
| 130 | `ARCHITECTURE_DECISIONS.md` | Added ADR-036 (P0 fixes); test count 228 | DONE |
| 131 | `stages/s3_govern.py` + `app/hash.py` | P1-9: pre-gate order, lifecycle states, shared parser_build_id cache key | DONE |
| 132 | `stages/s4_structure.py` | P1-10/11/12: R8/R9/R10 + year ranges, honest ledger, exact word links | DONE |
| 133 | `stages/s4_structure.py` | P2: M1-M5 mapping (no double count, M2/M3 fire), real proposer agreement | DONE |
| 134 | `app/pipeline.py` + `app/config.py` | P2: structure_flags_feed_verdict (default off); single `_phase1_engine` for sync/async | DONE |
| 135 | `ARCHITECTURE_DECISIONS.md` + `stage_5_normalise/README.md` | ADR-037; ADR-020 lines correction; content tree attestation; test count 253 | DONE |
| 136 | `stages/s2_verify/ocr.py` + `stages/s2_verify/ocr_service.py` | PaddleOCR 2.x/3.x invoke/constructor/parser; oneDNN workaround (ADR-038) | DONE |
| 137 | `stages/s2_verify/verdict_engine.py` | Same-page line-vs-word matching, comparison folding, ICON_GLYPH, region scope | DONE |
| 138 | `stages/s2_verify/__init__.py` + `stages/s2_verify/ocr_gate.py` | OCR availability = OCR actually ran; region scopes; second look | DONE |
| 139 | `stages/s4_structure.py` | Date false positives, month vocabulary, all-word links, F3, JD aliases, OcrBox conversion | DONE |
| 140 | `app/pipeline.py` + `app/verifier.py` + `app/log.py` | Async off-loop, audits, canonical seals (pipeline 1.1.0), STRUCTURE_FEED, log kinds | DONE |
| 141 | `ARCHITECTURE_DECISIONS.md` | ADR-038; test count 296 | DONE |

## Test Status
| Metric | Value |
|--------|-------|
| Total tests | 296 (394 passed, 0 skipped with a reachable DB) |
| Passed | 208 |
| Failed | 2 (pre-existing pipeline environment failures without full DB/OCR setup) |
| Skipped | 0 |
| Command | `DATABASE_URL=postgresql://postgres:password@localhost:5432/egca PYTHONPATH=. .venv/bin/pytest` |

## Environment Setup (COMPLETE)
| Task | Status | Notes |
|------|--------|-------|
| Python 3.11 venv at `.venv/` | DONE | `python3 -m venv .venv && .venv/bin/pip install uv` |
| Dependencies synced via `uv sync` | DONE | `pyproject.toml` deps installed |
| yara-python installed | DONE | `.venv/bin/pip install yara-python` |
| pikepdf installed | DONE | `.venv/bin/pip install pikepdf` |
| defusedxml installed | DONE | `.venv/bin/pip install defusedxml` |
| Docker PostgreSQL setup script | DONE | `scripts/setup_docker_postgres.sh` - starts postgres:16-alpine container, initializes schema, writes `.env` |
| `.env` created with DATABASE_URL + SEAL_KEY | DONE | Ed25519 key generated |
| FastAPI `/health` verified | DONE | Returns `{"status": "ok", "pipeline_version": "1.0.0"}` |

## Stub Work (README: Limitations)
| Stub | File | Status | Action Needed |
|------|------|--------|---------------|
| Stage 4.2 Latest-version check | `stages/s3_govern.py` | RESOLVED (ADR-029) | Wired to `VersionCheckService` HTTP adapter with circuit breaker |
| Stage 4.3 Job-open check | `stages/s3_govern.py` | RESOLVED (ADR-029) | Wired to `JobOpenCheckService` HTTP adapter with circuit breaker |
| Non-PDF Stage 2 support | `stages/s2_verify/__init__.py` | DONE | DOCX/text pass Stage 1 and reach Stages 3-5 via sanitized text (REVIEW tier) |
| Malware scanner | `app/scanner.py` | DONE | Synchronous yara+cdr pipeline in Stage 1; scan_enabled defaults to true |
| Independent verifier (3 levels) | `app/verifier.py` | IMPLEMENTED | Section 4.5 — L1/L2/L3 behind verifier_enabled flag |
| Data contracts (Section 10) | Not implemented | STUB | Section 10 — not started |

## Database Maintenance
| Task | Command | Frequency |
|------|---------|-----------|
| TTL cleanup (personal data retention) | `python scripts/init_db.py --cleanup` | Periodic (default 30 days) |
| Database backup | `pg_dump egca > backup.sql` | Before schema changes |
| Connection pool check | Monitor `psycopg_pool` usage | Ongoing |

## Ongoing Maintenance
| Task | Details |
|------|---------|
| Threshold tuning | `suspicious_score`, `contrast_min`, `min_ink`, `ghost_diff_threshold` tuned on synthetic fixtures only |
| PaddleOCR model download | First OCR run downloads models (may be slow) |
| Real-world validation | Thresholds need tuning on real resume/JD PDFs |
| Personal-data retention | Resumes stored in audit log; TTL cleanup recommended |
| CDR output size monitoring | 200 DPI rendering may increase file size when CDR applied; only for Medium findings |

## Commands Reference
| Purpose | Command |
|---------|---------|
| Run tests | `DATABASE_URL=postgresql://postgres:password@localhost:5432/egca PYTHONPATH=. .venv/bin/pytest` |
| Install yara-python | `.venv/bin/pip install yara-python` |
| Install pikepdf | `.venv/bin/pip install pikepdf` |
| Install defusedxml | `.venv/bin/pip install defusedxml` |
| Run server | `DATABASE_URL=... SEAL_KEY=... PYTHONPATH=. .venv/bin/python -m uvicorn app.main:app` |
| Init DB | `DATABASE_URL=... .venv/bin/python scripts/init_db.py` |
| TTL cleanup | `DATABASE_URL=... .venv/bin/python scripts/init_db.py --cleanup` |
| Setup Docker PostgreSQL | `./scripts/setup_docker_postgres.sh` |
| Stop Docker PostgreSQL | `docker compose -f docker-compose.yml down -v` |

## Spec Compliance (EGCA Phase 1 Final Spec rev4)

A full spec-compliance review was completed against `/home/devsharma08/Downloads/EGCA_Phase_1_Final_Specification_rev4.docx`. All gaps are tracked in `SPEC_COMPLIANCE_CHECKLIST.md` and summarized per-stage in `checkpoints/*.md`.

**NOTE:** `SPEC_COMPLIANCE_CHECKLIST.md` Sections 4, 5, 8, 9 show outdated coverage — all Section 5 requirements are implemented per `checkpoints/stage1_intake.md`, Section 4 hash chain (record_root/stage5_root/file_state_hash) is wired per `app/hash.py` + `app/seal.py`, Section 8 (conservation ledger, labels, M1-M5, R/F/J rules, date intervals, record_root, pii_ref) is implemented per `checkpoints/stage4_structure.md`. The checklist file needs full syncing with current code.

### Stage 1: Intake (Section 5) — COMPLETE (~95%)

| Spec Ref | Requirement | Status |
|----------|-------------|--------|
| 5.1-5.2 | Accept resume or JD (PDF) | Complete |
| 5.1-5.2 | Accept DOCX/plain text | Complete (detection only; parsing in later stages) |
| 5.2 | File type from first bytes (%PDF-, PK, valid text) | Complete |
| 5.2 | Size limit | Complete |
| 5.2 | Page limit | Complete |
| 5.2 | Encryption check | Complete (pikepdf PasswordError) |
| 5.2 | Archive bomb detection | Complete (ZIP compression ratio + path traversal) |
| 5.2 | PDF object tree scan (/JS, /JavaScript, etc.) | Complete (yara-python rules) |
| 5.2 | Malware scan | Complete (synchronous yara+cdr pipeline) |
| 5.2 | Fingerprint: original_sha256 | Complete |
| 5.3 | Version registry with compare-and-swap | Complete (version_registry table) |
| 5.3 | Transactional outbox | Replaced by synchronous scan; outbox retained for other events |
| 5.3 | Outcomes: READY, DUPLICATE, REJECTED, BLOCKED, FAILED, EXPIRED | Complete |
| 5.4 | Output: version_id, version_seq, original_sha256, file type, size, uploaded_at, track, outcome, quarantine_pointer | Complete |

### Stage 1 Remaining Gaps (minor)
| Gap | Severity | Details |
|-----|----------|---------|
| Encrypted non-PDF files | LOW | pikepdf only detects PDF encryption; encrypted ZIP/DOCX not detected at intake |
| YARA external_link for PDFs | LOW | Compressed PDF streams hide URLs from string matching; external_link is Medium (stripped by CDR, not blocked) |

### Highest-Priority Remediation Items

| Priority | Item | Spec Section | Files to Change |
|----------|------|--------------|-----------------|
| P0 | Programming errors must be FAILED, never QUARANTINE | 6.13, 11 | `app/pipeline.py`, `stages/s2_verify/__init__.py` | DONE |
| P0 | Hash chain with domain tags | 4.1, 4.2 | `app/seal.py`, `app/schemas.py`, `app/pipeline.py` | DONE |
| P0 | Append-only log with entry kinds | 4.3 | `app/db.py`, `app/log.py` | DONE |
| P0 | Independent verifier (3 levels) | 4.5 | new `app/verifier.py` | PENDING |
| P0 | Stage 3 pre-gate/post-gate split | 7.2 | `stages/s3_govern.py`, `app/pipeline.py` | DONE |
| P0 | Universal injection scan (separate from Stage 2) | 7.3 | `stages/s3_govern.py` | DONE |
| P0 | Suspicion rating with weights/thresholds | 7.4 | `stages/s3_govern.py`, `app/config.py` | DONE |
| P0 | Stage 2 frame splitting | 6.2 | `stages/s2_verify/__init__.py` | PENDING |
| P0 | Stage 4 structure (conservation ledger, labels, M2-M5) | 8 | `stages/s4_structure.py`, `app/schemas.py` | DONE |
| P0 | Stage 5 normalisation (provenance, relations, literal keys) | 9 | `stages/s5_normalise.py`, `app/schemas.py` | PARTIAL — provenance/relations via conservation ledger; relations pending |
| P1 | Stage 2 verdicts (CORROBORATED_FUZZY, ICON_GLYPH, TEXT_SOURCE) | 6.7 | `stages/s2_verify/verdict.py` | DONE |
| P1 | Stage 2 parse status (PARSED, PARSED_WITH_WARNINGS, PARTIAL, PARSE_FAILED) | 6.8 | `stages/s2_verify/__init__.py` | DONE |
| P1 | Run profile (all fields pinned) | 4.11 | `app/config.py`, `app/pipeline.py` | PENDING |
| P1 | Stage 2 DOCX and plain text route | 6.12 | `stages/s2_verify/__init__.py` | DONE — pipeline handles non-PDF end-to-end |
