# Architecture Decision Record — EGCA Phase 1 DOC Processing

This document lists all architectural decisions for the DOC_PROCESSING_BY_VISION project, including the latest conditional CDR change.

---

## Decision ADR-001: Stage 1 Intake — File Type Support

**Status:** Implemented  
**Scope:** `stages/s1_intake.py`, `app/db.py`, `scripts/init_db.py`

Accept PDF, DOCX, and plain text uploads. File type detected from magic bytes (`%PDF-`, `PK\x03\x04`, valid UTF-8). Rejects unknown binary types.

**Outcome model:** READY, DUPLICATE, REJECTED, BLOCKED, FAILED, EXPIRED.

**Version registry:** Compare-and-swap registration keyed by `(sha256, track)` in `version_registry` table.

---

## Decision ADR-002: Stage 1 Intake — Malware Scanner Architecture (REVISED)

**Status:** Implemented  
**Scope:** `app/scanner.py`, `app/schemas.py`, `app/config.py`, `config/config.yaml`, `stages/s1_intake.py`, `app/pipeline.py`, `stages/s3_govern.py`

### Original (replaced)
Async scanner daemon (`scripts/run_scanner.py`) + clamav + transactional outbox pattern. Outbox entries (`file_scan_requested`) written alongside business data, processed by a polling daemon that writes results to `scan_results` table.

### Current (replacement)
**Synchronous 4-stage scanner pipeline in Stage 1 with conditional CDR:**

| Stage | Component | Action |
|-------|-----------|--------|
| 1 | Magic-Byte Check | Rejects spoofed extensions / non-PDF & non-DOCX binaries |
| 2 | Encryption Check | Rejects password-protected/corrupt PDFs (422) before YARA can't see inside |
| 3 | Zip-Bomb Guard | Rejects recursive/oversized DOCX archives & path traversal |
| 4 | yara-python scan | Detects embedded JS, auto-actions, VBA macros, DDE, external links |
| 5 | Structural Parse Check | pikepdf/pymupdf for PDF, defusedxml for DOCX — runs even on no-findings branch |
| 6 | CDR Reconstruction (conditional) | Applied ONLY when YARA finds Medium findings; High → BLOCKED |

**Removed:** `scripts/run_scanner.py`, clamav dependency, async outbox scan flow for malware.

**SanitizedArtifact output:** `sha256`, `raw_sha256` (immutable original hash), `file_type`, `original_size`, `sanitized_size`, `sanitized_bytes`, `scan_engine`, `infected`, `threat_name`, `findings`, `cdr_applied`, `cdr_method`, `sanitized_artifact_uri`, `scanned_at`.

---

## Decision ADR-003: Stage 1 Intake — Conditional CDR with Edge Case Hardening

**Status:** Implemented  
**Scope:** `app/scanner.py`, `app/pipeline.py`, `stages/s3_govern.py`

### Four edge cases addressed:

**Edge Case 1 — Zero-Day / Malformed Parser Blind Spot:**
Even on the "No findings" branch (YARA found nothing), a structural parse check runs:
- PDF: `pikepdf.open()` with page iteration, fallback to `pymupdf.open()` if pikepdf fails
- DOCX: `defusedxml.parse()` of `word/document.xml`
- If parsing fails → BLOCKED → QUARANTINE (never reaches Stage 2 with a corrupt file)

**Edge Case 2 — Encrypted / Password-Protected PDFs:**
Detected immediately after magic-byte check (before YARA). `pikepdf.open()` raises `PasswordError` → reject with clear reason. Never reaches YARA (which can't see inside encrypted streams).

**Edge Case 3 — Immutable Raw Bytes Preserved:**
`raw_sha256` field stores the SHA-256 of the original upload, immutable even after CDR. `sanitized_artifact_uri` field records where the derived sanitized artifact is stored. Both hashes recorded in PostgreSQL audit table for forensic reproducibility.

**Edge Case 4 — Refined YARA Severity Classification:**
- **High (always quarantine, never strip):** `/JavaScript`, `/JS`, `/AA`, `/Launch`, `/RichMedia`, `/EmbeddedFile`, `/XFA`, `vbaProject.bin`, `DDEAUTO`, `PasswordError`
- **Correction (ADR-041 A7):** `/OpenAction` is **Informational** (a standard, benign catalog key), not High; it never blocks on its own. A JavaScript or Launch action reached through `/OpenAction` is still blocked by the `/JS` `/JavaScript` `/Launch` rules, confirmed in decompressed object dictionaries (ADR-039).
- **Medium (safe to strip with targeted sanitization):** `/Metadata` (XMP), `/AcroForm` (non-XFA), `/Annotations`, external links (`http://`, `https://`, `file://`), DOCX custom properties (`docProps/custom.xml`)
- ZIP bomb detection moved from YARA (false positive on `PK` signature) to dedicated `zip_bomb_guard()`

---

## Decision ADR-004: Stage 3 Govern — Pre-gate / Post-gate Split

**Status:** Implemented  
**Scope:** `stages/s3_govern.py`, `app/pipeline.py`

**`govern_pre()`:** Runs before parsing. Checks idempotency cache, Stage 1 scan findings (Medium findings → REVIEW tier), epoch fencing stubs. Returns `{"proceed": bool, "reason": str}`.

**`govern_post()`:** Runs after Stage 2. Universal injection scan, suspicion rating with weights/thresholds, file state construction. Accepts `scan_findings` and `cdr_applied` from Stage 1. Returns `{"proceed": bool, "reason": str, "file_state": FileState}`.

**Suspicion rating:** Weighted sum of findings by severity (High/Medium/Low). Thresholds: REVIEW vs QUARANTINE.

---

## Decision ADR-005: Stage 2 Verify — No Re-scanning for Malware

**Status:** Implemented  
**Scope:** `stages/s2_verify/__init__.py`

Stage 2 trusts Stage 1's scan results. Clean files (`cdr_applied=False`) go through fast-path text extraction. Files where CDR was applied may require OCR path. No redundant malware scanning in Stage 2.

---

## Decision ADR-006: Database Schema — Tables

**Status:** Implemented  
**Scope:** `scripts/init_db.py`, `app/db.py`

| Table | Purpose |
|-------|---------|
| `version_registry` | CAS version registration keyed by `(sha256, track)` |
| `outbox` | Transactional outbox for reliable event publishing (retained for non-scan events) |
| `scan_results` | Malware scan results keyed by `sha256`; extended data in `payload` JSONB (original_size, sanitized_size, findings, cdr_applied, cdr_method) |
| `governance_audit_log` | Audit trail for gate decisions |

---

## Decision ADR-007: Config — Intake + Scanner Settings

**Status:** Implemented  
**Scope:** `app/config.py`, `config/config.yaml`

| Key | Default | Purpose |
|-----|---------|---------|
| `max_bytes` | 10,000,000 | Max file size |
| `max_pages` | 10 | Max pages per PDF |
| `max_pixels` | 50,000,000 | Max render pixels per page |
| `dpi` | 150 | Render DPI for pixel check |
| `max_compression_ratio` | 100 | Zip-bomb threshold |
| `max_zip_entries` | 10000 | Max ZIP entries per DOCX |
| `scan_enabled` | false | Enable malware scanning |
| `scan_engine` | "yara+cdr" | Scanner engine |
| `cdr_dpi` | 200 | CDR render DPI for PDF |
| `cdr_reconstruct_pdf` | true | Apply CDR to PDF |
| `cdr_reconstruct_docx` | true | Apply CDR to DOCX |

---

## Decision ADR-008: Test Coverage

**Status:** Implemented  
**Scope:** `tests/`

| File | Tests |
|------|-------|
| `tests/test_scanner.py` | 23 tests — magic byte, zip bomb, yara, CDR (full + targeted), clean passthrough, infected, external links (Informational), raw sha256, structural invalid, schema validation, legacy compat |
| `tests/test_s1_intake.py` | 25 tests — file type detection, safe filename, outcomes, version fields, cache hit, pipeline integration, version_registry key (owner/job/track), rejected file no READY row |
| `tests/test_pipeline.py` | 22 tests — clean/corrupt/oversized/injection, hash stability, cache hit, DOCX/text end-to-end, versions/timings, normal resume with metadata links (CLEAN), JavaScript PDF (QUARANTINE), raw+sanitized hash seal attestation |
| `tests/test_s2_verify.py` | 17 tests — font anomalies, injection, classification, verdict computation |
| `tests/test_s3_govern.py` | 3 tests — pre-gate clean, post-gate clean, post-gate quarantine |
| `tests/test_s4_structure.py` | 34 tests — sections, fields, date intervals, rule flags R1-R11, labels, manipulation flags M1-M5, JD track, sealed output, line-based segmentation, heading detection, line classification, R4/R5/R6/R7/R10, F1-F6, proposer, record_root stability |
| `tests/test_s5_normalise.py` | 13 tests — canonical skills, unknown skill, hash/seal, structure field changes report hash, negative pairs (Java≠JavaScript, C≠C#), provenance tags (STATED/NORMALIZED/INFERRED), status (PRESENT/UNMAPPED), skill relations, unmapped rate, fuzzy-from-config, Stage 5 fields in report_hash |
| `tests/test_verifier.py` | 6 tests — L1 integrity pass/fail, L2 reproduce, L3 non-PDF graceful, verify_all runs L1 |
| `tests/test_seal.py` | 2 tests — seal roundtrip, deterministic fields |
| `tests/test_log_chain.py` | 3 tests — append_log chain, verify_chain true, verify_chain detects tampering (skipped without PostgreSQL) |

**Total: 394 tests (394 passed; Postgres-marked tests run against a reachable DB in throwaway schemas, else skip).**

**Command:** `DATABASE_URL=postgresql://postgres:password@localhost:5432/egca PYTHONPATH=. .venv/bin/pytest`

---

## Decision ADR-009: Remaining Stubs / Known Gaps

| Stub | File | Status |
|------|------|--------|
| Stage 4.2 Latest-version check | `stages/s3_govern.py` | STUB — wire to external service |
| Stage 4.3 Job-open check | `stages/s3_govern.py` | STUB — wire to external service |
| Non-PDF Stage 2 support | `stages/s2_verify/__init__.py` | DONE — DOCX/text pass Stage 1 and reach Stages 3-5 via sanitized text |
| Malware scanner daemon deployment | `app/scanner.py` | scan_enabled defaults to true; set to false to disable |
| YARA external_link rule for PDFs | `app/scanner.py` | Limited — compressed PDF streams hide URLs from string matching; external_link is Medium severity (stripped by CDR, not blocked) |
| Encrypted PDF detection | `app/scanner.py` | pikepdf PasswordError detection; non-PDF encrypted files not detected |
| Independent verifier (Level 1-3) | `app/verifier.py` | IMPLEMENTED — L1 integrity (recompute hash + verify seal), L2 reproduce (re-run Stages 4-5), L3 re-read (re-run Stage 2). Gated behind `verifier_enabled=false`. |
| Data contracts (Section 10) | Not implemented | Section 10 — not started |

---

## Decision ADR-010: Rollback Considerations

If conditional CDR causes issues:
1. Set `scan_enabled=false` to bypass all scanning (reverts to pre-scanner behavior)
2. Set `cdr_reconstruct_pdf=false` and `cdr_reconstruct_docx=false` to skip CDR entirely
3. To restore universal CDR (old behavior), modify `scan_file()` to always call `cdr_reconstruct()` regardless of findings
4. To disable structural parse check, remove the `structural_parse_check()` call from `scan_file()`

If Stage 4 structure causes issues:
1. The `extract_structure()` replacement is fully backward-incompatible; pipeline gracefully falls back to empty `StructureResult` on exception
2. Set `track="resume"` default to disable JD-specific rules (J1-J3)

---

## Decision ADR-011: Stage 4 Structure — Replaced Thin Extractor with Full Spec-Compliant Implementation

**Status:** Implemented  
**Scope:** `stages/s4_structure.py`, `app/schemas.py`, `app/pipeline.py`, `stages/s5_normalise.py`

### Before (thin skeleton)
`extract_structure(clean_text, word_records)` returned `(List[Section], List[Field])` with:
- Linear `O(n*m)` word lookup via `_find_word_id()` (buggy with duplicate words)
- Only email/phone/date field extraction via regex
- Basic date consistency checks (future dates, end-before-start)
- No conservation ledger, no labels, no manipulation flags, no sealed output

### After (spec-compliant Stage 4)
`extract_structure(clean_text, word_records, track, uploaded_at)` returns `StructureResult` with:

| Feature | Spec Ref | Implementation |
|---------|----------|----------------|
| WordIndex O(1) lookup | 8.1 | `WordIndex` class replaces `_find_word_id()` |
| Section detection | 8.9 | Alias matching + line-based heuristics |
| Date intervals | 8.3 | `DateInterval` with start/end, `is_present` → `as_of` from `uploaded_at` |
| Labels | 8.4 | `CONTRADICTION`, `CONFLICT`, `FACT`, `NOT_EVALUATED` |
| Rule families | 8.4 | R1-R11, F1-F6, J1-J3 |
| Manipulation flags | 8.5 | M1-M5 from Stage 2 findings |
| Conservation ledger | 8.2 | Append-only `List[Dict]` audit entries |
| Sealed output | 8.8 | `record_root` (record_hash), `pii_ref` (SHA-256 of PII fields) |
| JD track | 8.6 | J1-J3 rules when `track="job_description"` |

### Optimizations
- `WordIndex`: `O(1)` text→word_id lookup vs `O(n*m)` linear scan
- `lookup()` (peek) vs `find()` (consume): prevents word double-consumption between section detection and field extraction
- Memoized date parsing: `_parse_date_cached()` avoids re-parsing duplicate date strings

---

## Decision ADR-012: Stage 5 Normalise — Integrated Structure Output

**Status:** Implemented  
**Scope:** `stages/s5_normalise.py`, `app/schemas.py`

`build_output()` now accepts optional `structure_result: StructureResult` and `clean_artifact_sha256`, populating all structure fields in `Phase1Output` and including them in `compute_report_hash()` so the seal attests to every piece of output data.

---

## Decision ADR-013: Single Audit Log — append_only_log is Canonical

**Status:** Implemented  
**Scope:** `app/log.py`, `app/db.py`, `scripts/init_db.py`

- `append_only_log` is the canonical audit store (BIGSERIAL, TIMESTAMPTZ, hash-chained entries)
- `governance_audit_log` is now a VIEW over `append_only_log` (backward compatible, no data deleted)
- `audit_insert()` writes through `append_log()` → `append_only_log`
- One-time backfill copies existing `governance_audit_log` rows into `append_only_log`
- Single-writer guard via `pg_advisory_xact_lock(hashtext('egca_log'))`
- `get_log_chain()` and `verify_chain()` work on PostgreSQL

---

## Decision ADR-014: Hash Chain Closure — block_hash + clean_artifact_sha256

**Status:** Implemented  
**Scope:** `stages/s2_verify/__init__.py`, `app/hash.py`, `app/schemas.py`, `app/pipeline.py`, `stages/s5_normalise.py`

- `block_hash()` computed per block using `app.hash.block_hash()` (domain tag `egca/block/v1`)
- `clean_artifact_sha256 = clean_hash([...block hashes...])` computed as hash chain root
- `clean_artifact_sha256` field added to `Phase1Output`
- Included in `compute_report_hash()` so the seal covers the hash chain

---

## Decision ADR-015: Single Source of Truth for Thresholds

**Status:** Implemented  
**Scope:** `app/config.py`, `config/config.yaml`, `stages/s3_govern.py`, `stages/s2_verify/verdict.py`

- `review_threshold` (2.0) and `quarantine_threshold` (5.0) moved to config
- `s3_govern.py` reads thresholds from `config.review_threshold` / `config.quarantine_threshold`
- `verdict.py` reads thresholds from `config` directly (no longer imports from s3_govern)
- `scan_poll_interval` and `scan_max_attempts` marked DEPRECATED (scanner runs synchronously)

---

## Decision ADR-016: Non-PDF Support End-to-End

**Status:** Implemented  
**Scope:** `app/pipeline.py`

- DOCX files: CDR extracts clean text → Stage 2 verify skipped (minimal CLEAN verdict) → Stages 3-5 process extracted text
- Text files: raw bytes used as clean text → same flow as DOCX
- `clean_artifact_sha256` computed even for non-PDF (hash of empty block list)
- Tests added for DOCX and .txt end-to-end pipeline

---

## Decision ADR-017: Scan Layer Provenance

**Status:** Implemented  
**Scope:** `app/scanner.py`, `app/schemas.py`, `stages/s1_intake.py`, `app/pipeline.py`

- `ScanFinding.scan_layer` field added: "raw"|"yara"|"structural"|"cdr"|"encryption"|"zip"
- Raw pre-scan blocks (archive bomb, suspicious PDF object) emit ScanFindings with `scan_layer`
- `scan_result_insert_full()` persists findings with layer info to `scan_results`
- Raw pre-scan layer preserved (not removed)

---

## Decision ADR-018: Stage 1 Intake — Move register_version() After All Checks

**Status:** Implemented  
**Scope:** `stages/s1_intake.py`

- `register_version()` is now called only after ALL intake checks pass (filename, size, file type, encryption, page/pixel limits, archive bomb, suspicious PDF object scan, synchronous malware scan)
- REJECTED/BLOCKED files never leave a READY row in `version_registry`
- Version registration happens immediately before the READY return

---

## Decision ADR-019: Stage 1 Intake — scan_enabled Wiring

**Status:** Implemented  
**Scope:** `stages/s1_intake.py`, `app/config.py`, `config/config.yaml`

- When `scan_enabled=False`: `scan_file()` is skipped entirely; sanitized artifact is a passthrough of original bytes with `cdr_applied=False`, `infected=False`, no findings
- When `scan_enabled=True`: full yara+CDR scan runs
- Config key `scan_enabled` default remains `true`, preserving synchronous scan behavior

---

## Decision ADR-020: Stage 4 Structure — Typography + Line-Based Segmentation

**Status:** Implemented  
**Scope:** `stages/s4_structure.py`, `app/schemas.py`, `app/config.py`, `config/config.yaml`

**New architecture:** Replaces pure alias-matching section detection with line-based structural analysis:

| Component | Description |
|-----------|-------------|
| Line building | Group word_records by `(page, rounded y0)` into Line objects with typography metadata (size_max, size_median, bold_ratio, caps_ratio, x0, gap_before) |
| Heading score | 2+ signals required: alias match (strong), size_max ≥ 1.2× body_median, bold_ratio ≥ 0.6, caps/Title-case, short line ≤60 chars, gap_before > gap_ratio × line_pitch |
| Section segmentation | New section starts at each HEADING or wide gap (> gap_ratio × line_pitch) |
| Line classification | HEADING | BODY | LIST_ITEM | PAGE_FURNITURE (same text at same position on ≥2 pages) |
| Conditional | Gated behind `structure_layout_enabled` (default true); when off, falls back to legacy alias-only detection |

**Config keys:** `structure_layout_enabled` (true), `heading_size_ratio` (1.2), `gap_ratio` (1.5)

**Output:** `StructureResult.lines` (Stage 4, `List[Line]`) populated with line-level data (corrected: `SanitizedArtifact` has no `lines` field); `record_root` hash includes line data rounded to 1 decimal/2 decimals for determinism

---

## Decision ADR-021: Stage 4 — Typography Fields on WordRecord/MatchedWord

**Status:** Implemented  
**Scope:** `app/schemas.py`, `stages/s2_verify/__init__.py`, `stages/s2_verify/verdict.py`

- `WordRecord` gains optional `size`, `bold`, `color`, `font` fields (additive, default None)
- `MatchedWord` gains same optional fields
- `_extract_text_words()` populates typography from pymupdf span data (bold = font flag 16 or font name contains bold/black/heavy)
- `classify_text_layer()` passes typography through to MatchedWord
- Backward compatible: OCR-only words and existing code work with None defaults

---

## Decision ADR-022: Stage 4 — Preserve Line Breaks in Clean Text

**Status:** Implemented  
**Scope:** `stages/s2_verify/verdict.py`

- `build_clean_text()` / `_reading_order_text()` now groups words by `(page, rounded y0)` into lines and joins with `\n` between lines
- Within each line, words sorted left-to-right by x0
- Downstream Stage 4 structure detection benefits from preserved line structure

---

**Last Updated:** 2026-11-28  
**Total Tests:** 296 (293 passed, 3 skipped)

---

## Decision ADR-023: Stage 4 — Complete Rule/Flag Wiring (Section 8.4-8.5)

**Status:** Implemented  
**Scope:** `stages/s4_structure.py`, `app/schemas.py`, `app/config.py`, `config/config.yaml`

### New rules wired (additive, behind existing flags where applicable)
| Rule | Description | Implementation |
|------|-------------|----------------|
| R4 | Out-of-order sections | Section order index comparison; flags when sections appear out of canonical order |
| R5 | Unknown section | Section name not in canonical alias list |
| R6 | Invalid email format | Loose email pattern (`@` present) that doesn't match strict EMAIL_RE |
| R7 | Invalid phone format | Loose phone pattern (6+ digits with separators) that doesn't match strict PHONE_RE |
| R10 | Employment gap > 6 months | Gap between consecutive date interval starts > 180 days |

### New formatting rules (F1-F6, behind `structure_layout_enabled`)
| Rule | Description |
|------|-------------|
| F1 | Mixed date formats in date intervals |
| F2 | Inconsistent header font sizes (heading lines with different size_max) |
| F3 | Overlapping text blocks (word bboxes overlap) |
| F4 | Text outside margins (x0 < 40 or x1 > 572 on 612pt page) |
| F5 | Unusual character spacing (width/char > 15pt) |
| F6 | Watermark/background (PAGE_FURNITURE lines present) |

### New manipulation flags (M4, M5)
| Flag | Description | Source |
|------|-------------|--------|
| M4 | Invisible-but-extracted | Word flag `not_visible` or `invisible` (not `hidden`) |
| M5 | Anomalous font map | Word flag `font_anomaly` or `anomalous_font` |

### Config
- `structure_proposer_enabled` (default false) — §8.7 optional proposer with agreement gate
- Conservation ledger upgraded to line/char-level (placed vs unplaced)

All new fields included in `record_payload` → `record_root` → `report_hash` with rounded floats.

---

## Decision ADR-024: Stage 5 — Normalisation with Provenance, Status, Relations (Section 9)

**Status:** Implemented  
**Scope:** `stages/s5_normalise.py`, `app/schemas.py`, `app/config.py`, `config/config.yaml`, `config/taxonomy.yaml`

### Features
| Feature | Description | Config |
|---------|-------------|--------|
| Negative pairs | Java≠JavaScript, C≠C# blocklist | `negative_pairs` in config.yaml |
| Provenance tags | STATED (exact/alias match), NORMALIZED (fuzzy match), INFERRED (unknown) | `config.fuzzy_threshold` |
| Status | PRESENT (in taxonomy), UNMAPPED (not in taxonomy) | — |
| Skill relations | From taxonomy `related` field | — |
| Value normaliser | Units: years, months, percent, usd, date | `normalise_jd_enabled` (default false) |
| Invariants | One canonical per token, unmapped rate tracked | — |
| Taxonomy version | Recorded in output | `taxonomy_version` field |

### Config
- `normalise_jd_enabled` (default false) — JD track value normalisation
- `negative_pairs` — list of [a, b] pairs that block each other
- `verifier_enabled` (default false; Config and config.yaml agree) — independent verifier gate

All new fields included in `compute_report_hash` so the seal attests to them.

---

## Decision ADR-025: Independent Verifier (Section 4.5)

**Status:** Implemented  
**Scope:** `app/verifier.py` (new file), `app/config.py`, `config/config.yaml`

### Verification levels
| Level | Description | Gate |
|-------|-------------|------|
| L1 Integrity | Recompute report_hash from output, compare with stored; verify seal signature | `verifier_enabled` |
| L2 Reproduce | Re-run Stages 4-5 on stored data, compare report_hash | `verifier_enabled` |
| L3 Re-read | Re-run Stage 2 verify on original bytes, compare clean_artifact_sha256 | `verifier_enabled` |

All levels behind `verifier_enabled` (default false). When on, the pipeline runs L1-L3 per upload and appends a `VERIFIER_RESULT` log entry. New file only; no existing code modified.

**Last Updated:** 2026-11-28  
**Total Tests:** 296 (293 passed, 3 skipped)

---

## Decision ADR-026: Stage 2 Verify — Component Decomposition

**Status:** Implemented
**Scope:** `stages/s2_verify/text_extractor.py` (new), `stages/s2_verify/rules_engine.py` (new), `stages/s2_verify/render_engine.py` (new), `stages/s2_verify/ocr_gate.py` (new), `stages/s2_verify/injection_scanner.py` (new), `stages/s2_verify/verdict_engine.py` (new), `stages/s2_verify/__init__.py` (slimmed to orchestrator)

### Motivation
`verify_pages()` was a 375-line function with 10 responsibilities, creating maintenance risk and making unit testing of individual concerns impossible.

### Decomposition
| Component | File | Responsibility |
|-----------|------|----------------|
| Text extraction | `text_extractor.py` | `_extract_text_words()`, `_word_id()`, `_image_area_ratio()` |
| Rules engine | `rules_engine.py` | `cheap_rules()`, `font_rules()`, `injection_scan()` (moved from `rules.py`) |
| Render engine | `render_engine.py` | `render_page()`, `make_text_erased()`, `ghost_diff()`, `contrast()`, `_crop()` (moved from `render.py`) |
| OCR gate | `ocr_gate.py` | `run_ocr_gate()`, `_determine_regions()`, `_audit_sample()` |
| Injection scanner | `injection_scanner.py` | `scan_injection_sources()` — metadata/links/annotations |
| Verdict engine | `verdict_engine.py` | `classify_text_layer()`, `compute_verdict()`, `build_clean_text()` (moved from `verdict.py`) |

### Backward Compatibility
`rules.py`, `render.py`, `verdict.py` retained as re-export shims so existing test imports (`from stages.s2_verify.rules import ...`) continue to work without modification.

### Dependency Graph (DAG — no cycles)
`text_extractor` → (none) · `rules_engine` → (config) · `render_engine` → (config) · `ocr_gate` → `ocr`, `render_engine`, `rules_engine`, `text_extractor` · `injection_scanner` → `rules_engine` · `verdict_engine` → `rules_engine`, `ocr` · `__init__` → all above

### Orchestrator
`verify_pages()` reduced to ~95 lines: iterate pages → extract → rules → render/ghost/contrast → OCR gate → classify → injection scan → verdict → clean text → block hashes → return 9-tuple (signature unchanged).

**Last Updated:** 2026-11-28  
**Total Tests:** 296 (293 passed, 3 skipped)

---

## Decision ADR-027: OCR Service Architecture — Batch, Thread-Safe, Circuit-Breaker

**Status:** Implemented
**Scope:** `stages/s2_verify/ocr_service.py` (new), `stages/s2_verify/ocr_gate.py` (updated), `app/main.py` (lifespan warm-up), `app/circuit_breaker.py` (new), `app/config.py` + `config/config.yaml` (new keys)

### Motivation
- Global `_ocr_singleton` in `ocr.py` not thread-safe under concurrent requests
- First-request latency spike (~30-60s model download + init)
- Per-region OCR calls: O(n_regions) inferences instead of O(1) per page

### Architecture
| Feature | Implementation |
|---------|---------------|
| Thread-safe singleton | `OCRService.__new__()` with `threading.Lock` |
| Model pre-load | `warm_up()` called at FastAPI lifespan startup |
| Batch OCR | `batch_ocr_page()` — one `predict()` per page |
| Circuit breaker | 3 failures → 30s open; falls back to text-layer only |
| Health check | `health_check()` returns `{ready, model_loaded, circuit_state, failures, total_calls}` |

### Config Keys
| Key | Default | Purpose |
|-----|---------|---------|
| `ocr_timeout` | 30 | Seconds per OCR call |
| `ocr_circuit_failure_threshold` | 3 | Failures before circuit opens |
| `ocr_circuit_open_seconds` | 30 | Circuit open duration |
| `ocr_batch_enabled` | true | Enable batch OCR mode |

**Last Updated:** 2026-11-29  
**Total Tests:** 296 (293 passed, 3 skipped)

---

## Decision ADR-028: Async Pipeline — Page-Level Concurrency

**Status:** Implemented
**Scope:** `stages/s2_verify/__init__.py` (verify_pages_async), `app/pipeline.py` (run_phase1_async), `app/main.py` (dual pools)

### Motivation
Fully synchronous pipeline blocks FastAPI during verification. CPU-bound render blocks I/O-bound OCR.

### Architecture
| Phase | Concurrency | Executor |
|-------|------------|----------|
| Extract + render | Sequential | Main thread (PyMuPDF not thread-safe) |
| Ghost diff + contrast | Concurrent | ProcessPoolExecutor |
| OCR batch | Concurrent | ThreadPoolExecutor |
| Classify + verdict | Sequential | Main thread |

### Bounded Concurrency
`asyncio.Semaphore(max_concurrent_pages)` (default 4) prevents resource exhaustion.

### Backward Compatibility
`verify_pages()` and `run_phase1()` sync paths preserved for tests.

---

## Decision ADR-029: Stage 3 Govern — External Service Integrations

**Status:** Implemented
**Scope:** `stages/s3_govern_services.py` (new), `stages/s3_govern.py` (updated)

### Motivation
`latest_version_ok()` and `job_open_ok()` were stubs. Epoch fencing, state watcher, near-duplicate check unimplemented.

### Architecture
| Service | Abstract Base | HTTP Adapter | Fail-Open Default |
|---------|--------------|--------------|-------------------|
| Version check | `VersionCheckService` | `HttpVersionCheckService` | `NullVersionCheckService` |
| Job open | `JobOpenCheckService` | `HttpJobOpenCheckService` | `NullJobOpenCheckService` |
| Near-duplicate | `NearDuplicateService` | `HttpNearDuplicateService` | `NullNearDuplicateService` |

### Integration
- `govern_pre()`: version check → SUPERSEDED → job check → ARCHIVED_INACTIVE
- `govern_post()`: near-duplicate → NEAR_DUPLICATE finding

---

## Decision ADR-030: Circuit Breaker Pattern

**Status:** Implemented
**Scope:** `app/circuit_breaker.py` (new)

### Problem
No circuit breakers on external/OCR/DB calls. Cascading failures possible.

### Solution
`CircuitBreaker` class with `failure_threshold`, `open_seconds`, `call()`, `status()`, `reset()`.
5 pre-configured instances: OCR (3→30s), Render (3→30s), DB (5→30s), Version (3→60s), Job (3→60s).

---

## Decision ADR-031: Observability — Metrics, Tracing, Structured Logging

**Status:** Implemented
**Scope:** `app/observability.py` (new), `app/main.py` (/metrics, /health), `app/db.py` (transaction, db_execute)

### Metrics
Prometheus `/metrics` endpoint: counters (pipeline, DB, OCR), histograms (stage/DB duration), gauge (circuit state).

### Health
`/health` returns dependency health: DB, OCR, circuit breakers.

### Logging
Structured JSON with correlation IDs via `ContextVar`.

### DB Optimization
Connection pool sizing from config, `transaction()` context manager, `db_execute()` with circuit breaker.

---

## Decision ADR-032: Capped Scoring — Preventing False QUARANTINE from Formatting Rules

**Status:** Implemented
**Scope:** `stages/s3_govern.py` (`compute_suspicion()`), `stages/s2_verify/rules_engine.py` (`RULES` registry)

### Motivation
F1-F6 formatting rules (mixed date formats, inconsistent fonts, overlapping bboxes, margins, char spacing, watermark) fire on every page and individually weigh little, but cumulatively could push a well-formatted document over the QUARANTINE threshold (5.0), causing false QUARANTINEs.

### Solution
Per-rule caps in the `RULES` registry (`rule_id → (severity, weight, cap, hard)`). Each rule's findings are capped per type (e.g., TINY_FONT cap 3, INJECTION_WEAK cap 5). M2-M5 manipulation flags can lift CLEAN→REVIEW but never QUARANTINE alone. Informational flags weigh 0.

### Caps per rule
| Rule | Weight | Cap |
|------|--------|-----|
| TINY_FONT | 3.0 | 3 |
| INJECTION_WEAK | 1.0 | 5 |
| MISMATCH | 4.0 | 3 |
| TEXT_SOURCE | 8.0 | 3 |
| HIDDEN_TEXT | 8.0 | 1 |

---

## Decision ADR-033: Non-PDF Parity — DOCX/Text Route to REVIEW

**Status:** Implemented
**Scope:** `stages/s1_intake.py` (file type detection), `app/pipeline.py` (non-PDF handling), `stages/s2_verify/__init__.py` (no visual verify for non-PDF)

### Motivation
Stage 2 visual verify requires a pymupdf Document, which only PDFs provide. Non-PDF files (DOCX, plain text) cannot go through render/ghost-diff/contrast/OCR.

### Solution
Non-PDF files pass Stage 1 intake (text extracted), then skip Stage 2 verify entirely. The pipeline routes them to Stages 3-5 via sanitized text as `clean_text`, with `file_type=docx`/`text`. The verdict is `REVIEW` with reason `non_pdf_synthetic_provenance_review` and rule `NON_PDF_PARITY` — never hardcoded CLEAN since visual witness is unavailable.

---

## Decision ADR-034: Fail-Fast DB — Programming Errors → FAILED, Never QUARANTINE

**Status:** Implemented
**Scope:** `app/pipeline.py` (all stage try/except blocks)

### Motivation
Programming errors (missing DB pool, None dereference, schema validation failures) were being routed to QUARANTINE, incorrectly implicating document content for system bugs.

### Solution
Every stage in `run_phase1()`/`run_phase1_async()` is wrapped in try/except. Programming errors produce status `FAILED` (not QUARANTINE), preserving the hash chain and sealing. Only genuine content findings (strong injection, suspicion score above threshold) produce QUARANTINE.

---

## Decision ADR-035: Stage 4 §8.9 Content Tree Extraction

**Status:** Implemented (backend + frontend ContentTree view, ADR-036)
**Scope:** `stages/s4_structure.py`, `app/schemas.py`, `app/config.py`, `config/config.yaml`, `stages/s5_normalise.py`, `app/pipeline.py`

### Motivation
Section 8.9 requires a structured content tree that captures hierarchical document relationships beyond flat sections/fields. The content tree should be optional (behind a flag) since it's a richer representation that increases processing overhead.

### Solution
Added `ContentTree` dataclass with `sections`, `fields`, `date_intervals`, `labels`, `manipulation_flags`, `conservation_ledger`, `record_root`, `pii_ref`, `track`, `content_tree` fields. `StructureResult` gained `content_tree: Optional[Dict]`. `Phase1Output` gained `structure_content_tree: Optional[Dict]`. `_build_content_tree()` in `s4_structure.py` constructs the tree when `config.structure_content_tree_enabled=True`; `s5_normalise.py` passes it through to `Phase1Output.structure_content_tree`.

### Config
- `structure_content_tree_enabled` (Config default false; config.yaml true) — §8.9 content tree extraction
- Backend + frontend ContentTree view implemented

### Output
- `StructureResult.content_tree` — populated dict when flag enabled
- `Phase1Output.structure_content_tree` — included in output, sealed in `report_hash`

## Decision ADR-036: P0 Architecture-Review Fixes

**Status:** Implemented
**Scope:** `stages/s3_govern.py`, `app/pipeline.py`, `stages/s4_structure.py`, `stages/s5_normalise.py`, `app/verifier.py`, `app/seal.py`, `app/schemas.py`, `config/config.yaml`, `frontend/src/components/ContentTree.tsx`, `frontend/src/components/ResultView.tsx`, `frontend/src/types/index.ts`

| # | Gap | Fix |
|---|-----|-----|
| P0-1 | S3 downgraded S2 QUARANTINE; forced every non-injection rule to Medium | `govern_post` consumes `Verdict.findings` with their real severities (fallback: only `INJECTION_STRONG` is High); a Stage 2 QUARANTINE stays QUARANTINE (`proceed=False`). S3 may escalate, never downgrade. |
| P0-2 | S4/S5 received `matched + ocr_only` (incl. MISMATCH / TEXT_SOURCE / NOT_VISIBLE) | `_clean_words()` passes only CORROBORATED / CORROBORATED_RENDER / OCR_ONLY (and synthetic VERIFIED) words. Excluded words are passed separately as `flag_records`, used only for M1/M4 manipulation evidence. |
| P0-3 | OCR-only documents crashed (`OcrBox` has no `word_id`/`flags`) | `_ocr_box_to_word()` converts OcrBox → word record (unique `ocr-<page>-<x>-<y>` ids). |
| P0-4 | Header dropped, sections flattened, Title-Case = heading, 12pt pitch | Implicit `contact` header section before the first heading; sections `\n`-joined; typography HEADING lines (size ratio or bold+caps, ≤5 words, same tier as alias headings) start sections; measured line pitch; heading detection needs alias/size/bold (Title-Case alone no longer enough); additive French aliases. |
| P0-4b | Content tree split on spaces, first project only, no name | Body lines split on `\n`; all project/experience entries; name/title from header block; `Category: a, b` skills; `structure_content_tree_enabled: true`; new frontend "Content Tree" tab with empty state. |
| P0-5 | DOCX/TXT words all on one synthetic line → no sections | `_synthetic_words()` gives one synthetic line per `clean_text` line (14pt pitch). |
| P0-6 | Negative pairs suppressed stated skills; every word normalised; tokens not in output | Negative pairs only block FUZZY merges; skills come from skills section / content tree (fallback: exact dictionary hits); new `Phase1Output.normalised_tokens` (attested in `report_hash`); `invariants`/`unmapped_rate` lifted correctly. `structure_content_tree` also attested in `report_hash`. |
| P0-7 | Verifier hashed `normalised_tokens=[]`, verified seal over the wrong bytes with no key, L2 rebuilt empty output, L3 read raw bytes after CDR | L1 uses `compute_report_hash` itself + verifies Ed25519 over `seal_payload()` with `public_key_b64()`; L2 rebuilds real sections/tokens/skills/verdict; L3 re-reads sanitized bytes when CDR applied; `verify_all` wired into both pipelines behind `verifier_enabled` (default false in Config **and** config.yaml) → `VERIFIER_RESULT` log entry. |
| P0-8 | Async path skipped scan/audit writes for BLOCKED/REJECTED/EXPIRED/FAILED | Shared `_audit()` / `_persist_blocked_scan()` used by sync and async paths. |

All changes additive (new optional fields, new helpers, new params with defaults); no table/column/field/hybrid layer removed. Tests: `tests/test_p0_fixes.py`.

## Decision ADR-037: P1/P2 Architecture-Review Fixes

**Status:** Implemented
**Scope:** `app/hash.py`, `app/pipeline.py`, `app/config.py`, `app/schemas.py`, `config/config.yaml`, `stages/s1_intake.py` (cache key only), `stages/s3_govern.py`, `stages/s4_structure.py`, `stages/s5_normalise.py`

| # | Gap | Fix |
|---|-----|-----|
| P1-9 | Pre-gate returned on Medium findings before version/job checks; SUPERSEDED/ARCHIVED_INACTIVE became FAILED; sync dropped `version_seq`; cache written with `parser_build_id=""` | Medium → REVIEW only after version/job checks; `SUPERSEDED` / `ARCHIVED_INACTIVE` are sealed + audited lifecycle states (additive `VerdictStatus` values); sync passes `version_seq`; one `app.hash.parser_build_id(cfg)` (now includes structure/normalise flags) for cache read (S1, S3) and write (S5). |
| P1-10 | Title-Case = heading; R10 start→start; R9 compared a sorted list; no year-only ranges; R8 used `date.today()` | Heading needs alias/size/bold; R10 = end → next start with overlap merging; R9 = per interval `end ≥ start`; ranges accept `YYYY`, `MM/YYYY`, French months, French "present" words; R8 relative to `as_of` (upload time), skipped without one (deterministic). |
| P1-11 | Ledger clamped placed ≤ total; nothing ever unplaced | total = all lines; placed = lines that landed in a section; unplaced = furniture / dropped lines (+ `unplaced_line_indices`). |
| P1-12 | `WordIndex` linked by substring ("java" → "javascript") | Exact, punctuation-insensitive word links only; multi-word needles link only if every part matches. |
| P2 | M1+M4 double-counted the same hidden word; M2/M3 never fired | `_manipulation_flags_for_word()`: one flag per family per word; M4 suppressed when M1 already fired; `COVERED_BY_SHAPE`→M3, `FONT_ANOMALY`/`PRIVATE_USE`/`GARBLED`→M2; legacy free-text flags still map (incl. `font_anomaly`→M5). |
| P2 | Stage 4/5 flags never reached the verdict | `_apply_structure_feed()` behind **`structure_flags_feed_verdict` (default false)**: M1-M5 and R8/R9 add Low findings and may lift CLEAN→REVIEW only (ADR-032 cap: never QUARANTINE; F1-F6 weigh 0); S5 negative-pair blocks add an Informational finding. Lifted verdict/file_state are sealed. |
| P2 | Proposer hard-coded `agreed: True` | Independent alias-only proposer over `clean_text`, Jaccard agreement vs primary segmentation, gate at `proposer_agreement_threshold` (default 0.8); disagreements recorded (in `record_root`). Still behind `structure_proposer_enabled` (default false). |
| P2 | Sync and async pipelines were two drifting copies | `_phase1_engine()` generator holds the whole flow once and yields a single Stage 2 request; `run_phase1` / `run_phase1_async` are thin drivers (`verify_pages` vs `await verify_pages_async`). Pure refactor, no flag: a flag would have meant keeping both copies (the drift). Side effect: async now honours the pre-gate cache hit like sync. Parity tests compare sealed output byte-for-byte. |

Tests: `tests/test_p1_p2_fixes.py`. Total 253 tests (250 passed, 3 skipped).

## Decision ADR-038: OCR Witness + Remaining Phase 1 Fixes

**Status:** Implemented
**Scope:** `stages/s2_verify/ocr.py`, `stages/s2_verify/ocr_service.py`, `stages/s2_verify/verdict_engine.py`, `stages/s2_verify/ocr_gate.py`, `stages/s2_verify/__init__.py` (Stage 2 edits approved for items 1-3), `stages/s4_structure.py`, `app/pipeline.py`, `app/verifier.py`, `app/log.py`, `app/config.py`, `config/config.yaml`, `pyproject.toml`

### Motivation
Real PaddleOCR never produced boxes in this environment (PaddleOCR 2.10 has no `predict()`, the constructor passed 3.x-only kwargs, and Paddle 3.x oneDNN breaks 2.x models with `OneDnnContext does not have the input Filter`). When OCR did run, it returns LINE boxes while the matcher expected WORD boxes, matched across pages, and treated pages that were never OCRed as OCR-checked, so clean résumés became TEXT_SOURCE / MISMATCH → QUARANTINE.

### Stage 2 OCR witness (P0)
| # | Fix |
|---|-----|
| 1 | `invoke_ocr()` calls `.ocr()` when present else `.predict()`; `new_paddle_ocr()` builds `PaddleOCR(lang="en", show_log=False)` with a `TypeError` fallback; on PaddleOCR 2.x + Paddle ≥ 3, oneDNN is disabled on `paddle.inference.Config` **only during construction**. `parse_ocr_output()` handles 3.x objects (`.boxes/.texts/.scores`), 3.x dict results (`rec_texts/rec_scores/rec_polys`) and 2.x lists (`[[box,(text,conf)],...]`). |
| 2 | `classify_text_layer`: same-page OCR only; IoU path first; line path = word centre inside an OCR line (+`ocr_margin`) and a fuzzy token match (`partial_ratio ≥ fuzzy_threshold`); a line is consumed only for the tokens its words cover, the rest stay OCR_ONLY. Comparison-only folding (never changes clean_text): accents, LaTeX spacing diacritics (`` `a``, `Aoˆut`), curly quotes, I/l/1 and O/0 confusables; positional containment for glued tokens (`inLinkedinYoutube`); French elisions; letter-spaced headings (`D I P L O M E S`). Icon-font glyphs (FontAwesome…) and bullet glyphs outside any line → `ICON_GLYPH` (no finding, not clean text); OCR's reading of a glyph is absorbed by it. |
| 3 | A page is OCR-available only if OCR actually ran on it (`page_ocr_used`); region-only OCR limits TEXT_SOURCE / MISMATCH to words inside an OCRed region (sync + async). **Second look** (`ocr_second_look_enabled`, default **on**, `ocr_second_look_max_regions` 20): lines the full-page OCR missed are re-OCRed as tight crops and re-classified. It only adds OCR evidence (a word still needs an OCR match), so it cannot hide a finding; it is a flag so it can be turned off. |

### P1
| # | Fix |
|---|-----|
| 4 | Date ranges skip phone / email / URL spans; year-only values bounded to 1950..(as_of + 6). Real phone spans = leading `+` or ≥ 9 digits, never a bare `YYYY - YYYY` (stops year ranges becoming phone fields). |
| 5 | `DATE_RE` month-year uses the EN+FR month vocabulary (`Engineer 2019`, `Windows 2019`, `Office 2016` are not dates). |
| 6 | `run_phase1_async` runs every non-Stage-2 engine step via `asyncio.to_thread` (strictly sequential → no concurrent pymupdf use); `verify_pages_async` stays on the loop; Stage 2 classification + second look also run in a thread. |
| 7 | Stage 2 exception and post-gate exception outputs are audited (`FAILED` / `PIPELINE_ERROR`). |

### P2
| # | Fix |
|---|-----|
| 8 | `WordIndex.find_all` / `lookup_all` → all word ids + union bbox (`find()` unchanged); fields and date intervals link all their words. |
| 9 | Canonical early-exit seal: `norm_hash(model_dump − signature/report_hash/timings_ms)` + real file_state hash. `pipeline_version` 1.0.0 → **1.1.0**; the verifier accepts legacy forms only for rows with an older `pipeline_version`. |
| 10 | `STRUCTURE_FEED` log entry `{upload_id, sha256, from, to, rules}` when the verdict feed lifts the tier. Log kinds `PIPELINE_FAILED`, `VERIFIER_RESULT`, `STRUCTURE_FEED` registered (VERIFIER_RESULT had been rejected by the kind check and dropped). |
| 11 | Defensive OcrBox → WordRecord in `extract_structure`; R11/F1 format set computed once; F3 only same page + same line with ≥ 25 % overlap; JD aliases `requirements`, `qualifications required`, `responsibilities`, `missions`; `[tool.pytest.ini_options] testpaths = ["tests"]`. |

### Operational note
Full-page PaddleOCR 2.x on CPU with oneDNN off takes ~33 s per page on the reference machine, above `ocr_timeout: 30` (ADR-015 thresholds unchanged). With the default timeout the full-page OCR call times out, the page is treated as not-OCRed and words keep the render witness. Raise `ocr_timeout` (or run OCR on faster hardware / PaddleOCR 3.x) for the OCR witness to apply on every upload. **Superseded by ADR-039 P1-5:** with paddleocr 3.4.1 + paddlepaddle 3.2.2 and mobile PP-OCRv5 models, a full page takes ~6 s, well inside `ocr_timeout: 30`, so the OCR witness now applies.

Tests: `tests/test_phase1_remaining.py`. Total 296 tests (293 passed, 3 skipped).


---

## Decision ADR-039: False Positives, OCR Speed/Parity, Contradictions, Reliability

**Status:** Implemented (all items)
**Scope:** `app/scanner.py`, `stages/s1_intake.py`, `stages/s2_verify/rules_engine.py`, `stages/s2_verify/__init__.py`, `stages/s2_verify/ocr_gate.py`, `stages/s2_verify/ocr_service.py`, `stages/s2_verify/ocr.py`, `stages/s3_govern.py`, `app/seal.py`, `app/verifier.py`, `app/log.py`, `app/jobs.py`, `app/main.py`, `app/db.py`, `app/pipeline.py`

### P0: false positives (direct bug fixes)
| Item | Fix |
|---|---|
| ZIP traversal | `zip_path_traversal_high` matches only ZIP containers (`uint32(0)==PK\x03\x04`, `..` path segment inside a local/central header name). The zipfile entry check remains the authoritative ZIP layer. |
| PDF action rules | Delimiter-aware patterns (`/AA[\s/<>\[\]()%]`, ...). A raw hit stays **High only when the key is confirmed in a decompressed object dictionary** (`xref_object(x, compressed=False)` for every xref, including object-stream members, plus the trailer). Unconfirmed hits are Informational. Keys present only inside compressed object streams now BLOCK (new coverage). An unparseable PDF fails closed (raw hit kept High). The Stage 1 raw pre-scan uses the same confirmation, so the raw layer is kept as a signal. |
| VBA / DDEAUTO | Only ZIP/OLE containers. DDE fields are also checked in decompressed DOCX XML. |
| MIXED_SCRIPT | Basic Latin + Latin-1 + Latin Extended A/B/Additional count as one script. Only letters are considered. Flags Latin mixed with another letter script (homoglyphs). |
| COVERED_BY_SHAPE | `get_drawings()` / `get_texttrace()` run once per page. Flags only opaque fills (`fill_opacity>=0.95`) painted after the word (seqno) that cover >= 50% of its bbox. It is a finding only when the render witness says the word is not visible; otherwise it is `COVERED_BY_SHAPE_INFO` (Informational, weight 0). |

Corpus (66 PDFs, `scripts/validate/corpus_measure.py`, results not committed), before -> after:

| Metric | Before | After |
|---|---|---|
| Stage 1 BLOCKED | 60/66 | 1/66 (CV_AkilalLeticia, real `/S /Launch`) |
| High YARA findings | 70 | 1 |
| MIXED_SCRIPT files | 53 | 0 |
| COVERED_BY_SHAPE files (High/Medium) | 47 | 0 (1 Informational) |
| Stage 2 seconds / page (no OCR) | 2.25 | 0.80 |
| `get_drawings()` calls / page | 369 | 0.85 |

### P1: OCR
- **Real timeout:** `OCRService` owns one long-lived single-worker executor. On timeout the call returns immediately and the page is OCR-failed; the inference finishes in the background and its result is dropped. The model loads outside the budget.
- **`ocr_audit_min_one_page`** (default `true`, the previous behaviour). Set to `false`, ~`audit_rate` of *documents* get one audited page (deterministic by sha256).
- **Async parity:** async Stage 2 calls the same `OCRService.batch_ocr_page` (timeout + circuit breaker) through `ocr_page_boxes`. Regions are decided on the loop thread.
- **Environment:** `/health` reports the PaddleOCR / Paddle pair (`supported_pair`, `onednn_workaround`).
- **Environment aligned (approved):** paddleocr 3.4.1 + paddlepaddle 3.2.2 (oneDNN on), a supported pair. Notes on the change:
  - paddlepaddle 2.6 + paddleocr 2.10 was rejected: Paddle 2.6 is built for numpy 1.x, and the project needs numpy 2.
  - Paddle 3.3.x crashes in oneDNN with the 3.x models.
  - PaddleX pins `pyyaml==6.0.2`, so the project floor moved from 6.0.4 to 6.0.2.
  - The 3.x pipeline is built lean: `PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`, batched recognition, no orientation/unwarping models.
  - Full-page OCR on 3 corpus CVs (`scripts/validate/ocr_bench.py`) went from 43.2 / 17.9 / 61.9 s (mean 41.0) to 5.7 / 3.6 / 8.9 s (mean 6.1). Accents are now recognised correctly. The ADR-038 oneDNN-off workaround remains for unsupported pairs only.

### P2: contradictions resolved
- **ADR-027 correction:** the OCR timeout did not bound latency before this ADR (the `with ThreadPoolExecutor` block waited for the worker). It now returns on time.
- **ADR-028 correction:** async OCR used `ocr_region` per region, without timeout or circuit breaker. It now uses the same OCR service as sync. **Deferred:** the `ProcessPoolExecutor` created in `app/main.py` is still unused (`_cpu_page_work` is not wired). **Resolved:** removed. The benchmark (`scripts/benchmark_process_pool.py`, 13 corpus pages, 4,390 words) measured ghost diff + contrast at 20 ms/page inline (0.26 s total) against 0.42 s with 2 workers and 0.46 s with 4, because image pickling dominates. `process_pool` stays `None` for API compatibility.
- **ADR-029 correction:** the near-duplicate service received `""` instead of the clean artifact hash. It now receives `clean_artifact_sha256`. A near-dup lifts CLEAN -> REVIEW.
- **ADR-032 correction:** Stage 3 scored with separate severity weights. `unified_scoring` (default `false`) makes Stage 3 use the Stage 2 RULES registry (one weight per rule family), so both stages report the same total. Thresholds are unchanged, and Stage 3 still never downgrades a Stage 2 QUARANTINE.
- **Seal key id:** see ADR-040 step 1.
- **CDR docstring:** targeted PDF CDR removes annotations only. It is dormant for PDFs while every PDF Medium rule is Informational.
- **Real SSE progress:** `_phase1_engine(progress=...)` emits `running` and `done` per stage with the engine's measured `timings_ms`, from both drivers, and callback errors never break the pipeline. The job manager forwards these thread-safely as SSE events. The final events carry each stage's real time, and `canonicalise` / `provenance_status` / `relations` map to `normalised_tokens`.

### P3: reliability
- **Uploads:** streamed in 1 MiB chunks. A 413 is returned above `max_bytes` before the body is buffered.
- **Jobs:**
  - Background tasks are kept as strong references (set + done-callback).
  - Finished jobs are evicted after `job_ttl_seconds` (default 3600).
  - Results are persisted in the **new** table `job_results` (`scripts/migrations/002_job_results.sql`), so `/jobs/{id}/result` survives restarts.
- **Non-blocking endpoints:** `/health` and `/audit/log` run their DB calls via `asyncio.to_thread`.
- **Log batching:**
  - `append_log_many` plus a per-upload `LogBatch` writes one transaction per upload under the same advisory lock. `prev_hash` chaining and order are preserved, and `verify_chain` is unchanged.
  - If the flush fails, the upload fails closed (FAILED output).
- **Cache:** cache hits are audited (`GATE_DECISION` / `CACHE_HIT` with the cached tier). The cache is read once per upload: Stage 1 reads it and the pre-gate reuses the result.
- **Dead code:** `_fail_closed` removed.
- **Postgres tests:** the `postgres` marker runs these tests in a throwaway schema and skips them when the DB is unreachable. They cover the cache with `parser_build_id`, `scan_result_insert_full`, `audit_insert`, every `LOG_ENTRY_KINDS` value, `append_log_many` + `verify_chain`, and `job_results`.
- **Gutter columns:** `column_gutter_detection` (default `false`), in `stages/layout_gutters.py`. Columns are found per page from vertical whitespace gutters (x-projection; width >= 2x median char width; empty over >= 60% of the text height; each side holds >= 25% of the characters, so right-aligned dates never form a column). Lines are grouped by y-centre relative to font height. It is used by Stage 2 reading order and Stage 4 line building, and hashes change only with the flag on. This also fixes the flag-off behaviour of reading column 0 across all pages before column 1.

### Incident (2026-11-29)
`tests/test_log_chain.py` ran `TRUNCATE TABLE append_only_log` in the database that `DATABASE_URL` points at. Previously it was skipped. Once the `.env` loader exported `DATABASE_URL` during a test run, it executed against the local dev database (`localhost:5433/egca`) and emptied its audit log. The fixture now runs in a throwaway schema and never touches real tables, and no test truncates a real table any more. The dev log cannot be restored from this repository; restore it from a database backup if one exists.

---

## Decision ADR-040: Phase 2.1: Typed-Entry Attestation, Sealed as_of / Key Id, Offline Verification

**Status:** Implemented
**Scope:** `stages/s4_structure.py`, `stages/s5_normalise.py`, `app/schemas.py`, `app/seal.py`, `app/verifier.py`, `app/pipeline.py`, `app/hash.py`, `frontend/src/components/ContentTree.tsx`, `frontend/src/types/index.ts`

The Phase 2 typed extraction (field provenance, completeness, spans, confidence) did **not** exist in the working tree when Phase 2.1 started. The items below were therefore implemented, not corrected. Layering was already correct: `record_root` held Stage 4 data only.

### Step 1: prerequisites
- **`Phase1Output.as_of`** is the ISO date used for R8, "Present" and entry durations. It is passed explicitly to `extract_structure(as_of=...)`, is never derived from `date.today()`, and is sealed in `report_hash`.
- **Key id:**
  - `seal_key_id` is the first 16 hex of sha256(raw public key). It is included in `report_hash` and in the signed payload `{stage5_root, file_state_hash, versions, key_id}`.
  - `SEAL_PUBLIC_KEY` (base64) verifies independently of the private key.
  - Rows from before 1.2.0 were signed without a key id and verify without it.

### Step 2: layering, verifier, vocabulary
- **Layering:** taxonomy / Stage 5 data feeds `report_hash` only, never `record_root` (tested).
- **Verifier levels:**
  - **L1** recomputes `report_hash` and verifies the Ed25519 signature and key id. It cannot recompute `record_root`, because the output has no lines; `record_root` is attested through `report_hash`.
  - **L2** re-runs Stages 4–5 **offline from a stored output**: clean words are `output.tokens`, `clean_text` is the tokens in reading order, `as_of` is `output.as_of`, and M1–M5 flags are rebuilt from stored evidence. It adds a provenance check: entry `word_ids` exist in the tokens, span bboxes equal the rounded token unions on that page, and pages match.
  - **L3** is unchanged (Stage 2 re-read, `clean_artifact_sha256`).
- **`taxonomy_version`:** independent of `rules_version`. It is the `version:` key of `config/taxonomy.yaml`, else sha256(file)[:12]. It is sealed and part of `parser_build_id` (the cache key).
- **Roles:** there is no role taxonomy (option b). Roles are emitted raw in `normalised_roles` with status `UNMAPPED`, and the Stage 4 value is never rewritten.
- **Vocabulary** (resume track only; job-description content trees are unchanged):
  - **`field_provenance`** per field. `STATED` means copied verbatim as a contiguous exact match on one line. `DERIVED` means computed or paired: duration, a date bound from another line, or a role split heuristically from a line it shares.
  - **Entry `provenance`** is `DERIVED` if any key field is `DERIVED`. `PRESENT` / `UNMAPPED` stay reserved for Stage 5 taxonomy mapping.
  - **`completeness`** is `COMPLETE` or `PARTIAL`. Required fields: experience (org, role, start), projects (name), education (institution, degree), certifications (name).
  - **`spans`** is `[{page, bbox}]`, one rounded bbox per page; a union never crosses pages. `page` is the first page.
  - **`word_ids`** cover entries, personal fields, links and skill items. They are exact words only, always inside the item's own section.
  - **`duration_months`** and `duration` are derived from start..end, or start..`as_of` when the entry is ongoing.
- **Confidence model v1**, sealed as `confidence_model: "v1"`:
  `confidence = round(clamp(0.5*required_ratio + 0.3*stated_ratio + 0.2*traced_ratio, 0, 1), 2)`
  - `required_ratio` = required fields present / required.
  - `stated_ratio` = `STATED` fields / provenance-bearing fields, excluding duration.
  - `traced_ratio` = text fields with ≥ 1 word id / text fields.
  - It is a deterministic heuristic score in [0,1], **not a probability**.

### Step 3: versioning, UI, scope
- **`pipeline_version` 1.2.0.** New report-hash keys apply only to 1.2.0+ rows; 1.0.0 and 1.1.0 rows verify with their own recipes.
- **Sealing fix:** Stage 4 `DateInterval` / `ManipulationFlag` dataclasses used to be hashed by `repr`, so stored rows with date intervals could not re-verify from JSON. 1.2.0 hashes them as canonical dicts, and older rows are recomputed through the dataclass `repr`.
- **UI:** the Content Tree tab shows STATED/DERIVED badges, completeness and confidence. Clicking an entry or chip highlights its source (page + bbox).
- **Scope:** typed entries apply to the `resume` track only.

### Step 4
ADR-039 completed as listed above.

Tests: 394 passed (including Postgres-marked tests against a live DB in throwaway schemas).


---

## Decision ADR-041: Phase A — Intake & Deterministic Verification Parity (Pipeline Version 1.3.0)

**Status:** Implemented  
**Scope:** `stages/s1_intake.py`, `stages/s1_precheck.py`, `stages/docx_text.py`, `stages/s2_verify/rules_engine.py`, `stages/s2_verify/verdict_engine.py`, `app/schemas.py`, `app/seal.py`, `app/verifier.py`

### Summary
1. **Intake Validation Order & Hostile Protection:** Fixed order of intake validation: empty/min-size (32 bytes) -> sanitized basename -> extension allowlist -> magic byte/content consistency -> structure validation (DOCX XML sanity, BOM detection). Blocks 20 hostile payload vectors including ZIP bombs, traversal, polyglot PDFs, and corrupted DOCX archives.
2. **Non-PDF Verdict Parity:** DOCX and TXT files receive identical injection scanning and verdict scoring as PDFs. Hidden runs (vanish, specVanish, webHidden), tiny fonts (<2pt), and white/near-white text in DOCX are isolated from clean text.
3. **ICON_GLYPH Unification:** Symbol/icon fonts and single-character dingbats/bullets/arrows are unified under `ICON_GLYPH` with weight 0.0. Eliminates false positives (`PRIVATE_USE`, `GARBLED`, `NOT_VISIBLE`) on social/bullet glyphs.
4. **NO_EXTRACTABLE_TEXT & OCR_UNAVAILABLE:** Empty/corrupted text layer produces `NO_EXTRACTABLE_TEXT` (REVIEW, not hard fail). OCR service unreachability records `OCR_UNAVAILABLE` with weight 0 (Informational audit trail).
5. **Report Hash Versioning:** Sealed output version bumped to `1.3.0`. Backward-compatible verification for stored `1.0.0`, `1.1.0`, and `1.2.0` outputs preserved.

---

## Decision ADR-042: Phase B — Multi-Tier Visual Verification (W1–W4)

**Status:** Implemented  
**Scope:** `stages/s2_verify/witness_tiers.py`, `stages/s2_verify/ocr_service.py`, `stages/s2_verify/__init__.py`, `stages/s2_verify/verdict_engine.py`

### Summary
1. **Tiered Witness Pipeline:** Replaces uniform full-page OCR with multi-tier verification:
   - **W1:** Fast raster ghost-diffing for erase and ink visibility.
   - **W2:** High-speed text-region detection across all pages to locate bounding boxes.
   - **W3:** Targeted crop recognition for flagged, unboxed, or low-confidence lines, plus a deterministic pseudo-random $K$-line audit sample ($K=8$).
   - **W4:** Full-page OCR fallback reserved exclusively for scanned/image-only pages.
2. **NOT_VISIBLE Corroboration:** `NOT_VISIBLE` findings from W1 raster differencing are treated as provisional and confirmed ONLY if W3 targeted recognition fails to read the word. When W3 reads the word, visibility is restored and the finding is recorded as `NOT_VISIBLE_UNCONFIRMED` (weight 0).
3. **Synchronous & Asynchronous Driver Parity:** Both `verify_pages` and `verify_pages_async` execute identical tier algorithms, ensuring matching clean artifact hashes and verdicts.

---

## Decision ADR-043: Phase C — Deterministic Layout Segmentation & Content Tree (Pipeline Version 1.4.0)

**Status:** Implemented  
**Scope:** `stages/s4_structure.py`, `stages/layout_blocks.py`, `app/schemas.py`, `app/seal.py`, `app/verifier.py`

### Summary
1. **Layout-Aware Block Segmentation:** Group lines into visual and typographic blocks using line pitch, vertical gaps, and font styles.
2. **Document Heading Styles & Levels:** Dynamic per-document heading style ranking (Level 1: canonical sections; Level 2: job/project/education entries). Eliminates spurious sections and duplicate section misclassifications.
3. **Name Band Extraction:** Candidate names are extracted from the largest font in the top band of the first page, strictly excluding canonical section headings.
4. **Letter-Spaced Heading Merging:** Merges fragmented letter-spaced characters (e.g. `E X P E R I E N C E` or French `d ’ i n t`) into canonical headings before segmentation.
5. **ContentTree Enrichment:** Structured representation of personal details, experience, projects, education, certifications, and skills with explicit STATED/DERIVED field provenance and verification tracking.

---

## Decision ADR-044: Phase D — Owner-Scoped Governance & Version Isolation

**Status:** Implemented  
**Scope:** `stages/s1_intake.py`, `app/db.py`, `scripts/init_db.py`, `scripts/migrations/003_owner_aware_versions.sql`

### Summary
1. **Owner-Aware Version Registry:** Replaces global `UNIQUE(sha256, track)` with `UNIQUE(owner, sha256, track)`. Multiple tenants or users uploading identical CVs/documents do not collide, overwrite version sequences, or leak state across boundaries.
2. **Migration 003:** Automatic idempotent schema migration (`003_owner_aware_versions.sql`) safely applied during DB initialization.

**Correction (2026-11-30, ADR-045):** as committed in `44421e7`, D1 was not working. After
migration 003 dropped `version_registry_sha256_track_key`, `register_version`'s
`ON CONFLICT (sha256, track)` raised *"there is no unique or exclusion constraint matching the ON
CONFLICT specification"* (reproduced on Postgres 16), so every upload on a database initialised by
`scripts/init_db.py` ended `EXPIRED version_register_error`. The `version_id` was also derived from the
sha256 only, so two owners still collided on the primary key and the second one fell back to the
first owner's version. Fixed in ADR-045. D2 (`unified_scoring` corpus diff and default) is **not done**.

---

## Decision ADR-045: Fixes for the issues left open after 44421e7 (Phases A–D) — pipeline_version 1.4.1

**Status:** Implemented (2026-11-30)
**Scope:** `stages/s2_verify/verdict_engine.py`, `stages/layout_gutters.py`, `stages/layout_blocks.py`,
`stages/s4_structure.py`, `stages/s1_intake.py`, `app/db.py`, `app/scanner.py`, `scripts/compat/check_contracts.py`,
`scripts/eval/eval_labelled.py`, `.env.example`, tests (`tests/test_adr045_fixes.py`, 4 stale tests corrected).

### Problems and fixes
1. **Punctuation dropped from clean text (Phase A3 + B side effect).** A punctuation-only word outside every OCR
   line became `ICON_GLYPH` even on pages / regions OCR never looked at. With the tiered witness most lines are
   never recognised, so `|` separators vanished ("Acme Corp | Engineer" → one org) and A3 also dropped every
   text-font dash ("2020 - 2023" → "2020 2023", "- Built APIs" → "Built APIs"). Fix: the early `ICON_GLYPH`
   classification is limited to icon fonts and private-use glyphs; a bullet / dash / separator in a text font goes
   through the normal witness flow (inside an OCR line → corroborated; outside every line of an OCRed region →
   `ICON_GLYPH`; never OCRed → render witness, trusted). The A3 *rule* is unchanged (weight 0, never NOT_VISIBLE /
   GARBLED / PRIVATE_USE). No verdict change: ICON_GLYPH has weight 0 either way.
2. **Gutter columns split the header band.** A full-width name/title line was cut at the column gutter and its tail
   ("Engineer") was read into the other column. Fix: `layout_gutters.spanning_words` keeps lines that run across a
   gutter with ordinary word spacing (≤ 1.2 × median char width) whole, in column 0 (Stage 2 reading order and
   Stage 4 lines). Only active with `column_gutter_detection`.
3. **Letter-spaced headings ("P R OF I L E", "EDUCATI ON", "C OMP E T ENCES").** The merge measured the gap against
   the previous glyph's width (a narrow "I" broke the run) and rejected fragments the extractor had glued ("OF").
   Fix: join on a font-size-relative gap (≤ 0.7 em); fragments of 2–5 letters may join a run in which ≥ 3 and at
   least half of the tokens are single letters.
4. **PAGE_FURNITURE false positive.** "Same position on ≥ 2 pages" compared x only, so a body line repeated in two
   jobs on different pages ("- Automated test suites") was removed as a running header. Fix: same x **and** y
   (± 4 pt).
5. **Owner-aware versions (ADR-044 D1).** `register_version` uses `ON CONFLICT DO NOTHING` (no target: works before
   and after migration 003); `version_id = sha[:16]:sha256(owner)[:8]:v<seq>` (not sealed anywhere, no hash
   change); a lost CAS looks up the owner's own row first, and the cross-owner fallback is used only on a legacy
   DB that still enforces `UNIQUE(sha256, track)`.
6. **Cache and as_of.** A cached output sealed with another day's `as_of` is treated as a miss (R8 / "Present"
   durations depend on it) and the refreshed result replaces the cache row (`ON CONFLICT … DO UPDATE`). Rows
   without `as_of` (pre-1.2.0) behave as before.
7. **Validation gate false alarms.** `COMPAT-W-001` claimed config weight keys corrupt scoring, but
   `compute_verdict` scores from the `RULES` registry first; the check now verifies the real contract (every emitted
   rule ID has a `RULES` entry) and reports the legacy weight table as LOW `COMPAT-W-002`. `COMPAT-SC-002` now
   checks that OCR-only words reach Stages 4/5 with a `word_id` (they do, via `_clean_words`). `COMPAT-LK-001` is
   skipped (not "out of sync") when `uv` is not installed. `COMPAT-CR-001`: `.env.example` now matches the compose
   password (a local placeholder, not a secret).
8. **`app/scanner.py` SyntaxWarning** (`"\/"` invalid escape in the YARA rules string, a future SyntaxError):
   invalid escapes doubled; the evaluated rules string is byte-identical (checked).
9. **Tests.** Legacy-row L1 helpers did not exclude the 1.4.0 `structure_blocks` field (a real old row never has
   it); the OCR_UNAVAILABLE test depended on the local OCR install; the declared-imports test mapped modules
   through *installed* distributions. All corrected. The labelled-set eval measured sub-section bounds on the
   parent's heading only; it now uses the section subtree.

10. **Word boxes were an equal split of the span (root cause).** `text_extractor._extract_text_words` divided each
    span's width equally among its words, ignoring their lengths and the per-character boxes PyMuPDF provides. A
    word after padding spaces was placed 50+ pt from where it is drawn, so OCR matching (TEXT_SOURCE / MISMATCH),
    ghost-diff crops (NOT_VISIBLE), columns and entry spans all worked on wrong geometry. Words are now built from
    `rawdict` character boxes (x-range = union of the word's glyphs; vertical range = the span's; word text
    unchanged); a char-offset proportional split is the fallback when a span has no char boxes.
11. **W2/W3 with real OCR** (these paths never ran in the environment where Phase B was written without the
    model): (a) near-identical detection boxes are deduplicated (IoU > 0.5) - both were recognised and the line
    entered clean text twice; (b) a detection box belongs only to the line whose vertical range holds its centre
    (padded line rects reached the next line); (c) each crop is clamped to its line ± 10 % height - detection boxes
    are taller than the line and the next line's ascenders turned "2020 - 2023" into "2020 3"; (d) the recognised
    scope of a line is its own word extent (x-padded only) - the padded scope judged the next line's words against
    this line's OCR text and quarantined a clean CV with TEXT_SOURCE.
12. **Full-width header lines in the legacy column split** (Stage 2 `_assign_columns` and Stage 4 XY-cut): the
    same `spanning_words` rule as #2, with crossings tested on both word centres and left edges. With real word
    boxes the tail of a contact line ("... 81 58") crossed the legacy break and was read into the right column.
13. **Tests that pinned the old OCR path.** `test_phase1_remaining` audit-page tests now set
    `ocr_tiered_witness: false` explicitly (they cover the W4 / audit-page fallback).
14. **C8 frontend:** `frontend/src/components/SectionTree.tsx` - the Sections tab shows level-2 sub-sections nested
    under their parent, the 1.4.0 section-record fields (original heading → canonical label, detection method,
    validation status, pages, blocks, confidence) and highlights the section's sealed blocks on a page sketch.
15. **Running locally on Linux:** `scripts/dev.sh` (Postgres via compose, idempotent `init_db`, backend :8000,
    frontend :5173). The reference environment is Python 3.11 + `uv sync` (PaddleOCR 3.4.1 / Paddle 3.2.2).

### Results (measured 2026-11-30, Ubuntu, Python 3.11 venv from `uv.lock`, PaddleOCR installed)
- Labelled synthetic set (20 CVs), real OCR: every field precision 1.0 / recall 1.0 (Phase 0 baseline: bounds 0.85,
  entry org 0.861, role 0.806). Before #11 it was 0.887 bounds / 0.833 role with one clean CV quarantined.
- Tests: 487 collected; 478 passed, 9 skipped without a test DB; the 6 Postgres-marked tests pass against
  `egca_test`.
- 66-CV corpus gate: see `PROGRESS_REPORT.md` and `docs/benchmarks/2026-11-30-adr045.md`.

---

## Decision ADR-046: Hardening against suspicious resumes; OCR, structure and normalisation fixes — pipeline_version 1.5.0

**Status:** Implemented (2026-11-30)
**Scope:** `stages/s2_verify/` (`raw_layer.py` new, `rules_engine.py`, `text_extractor.py`, `__init__.py`,
`verdict_engine.py`, `witness_tiers.py`, `injection_scanner.py`, `ocr.py`, `ocr_service.py`), `app/injection.py` (new),
`app/scanner.py`, `app/verifier.py`, `app/hash.py`, `app/pipeline.py`, `stages/s1_intake.py`, `stages/s3_govern.py`,
`stages/s4_structure.py`, `stages/layout_gutters.py`, `stages/s5_normalise.py`, `config/config.yaml`,
`config/taxonomy.yaml` (2.0.0, generated by `scripts/build_taxonomy.py`), `scripts/eval/csv_suite.py` (new),
tests (`tests/test_adr046_hardening.py`, 47 tests; 6 existing tests updated).
**Method:** three independent read-only reviews (intake/security, Stage 2/OCR, Stage 4/5), an adversarial suite built
from `resume_data.csv` (clean resumes in 4 layouts + 16 hiding / injection techniques, ground truth per document),
the reviewers' 31 hand-built attack PDFs, and the 2,484 public PDFs in `archive/` for false positives.

### Security: findings and fixes
1. **Unsigned outputs passed L1 (critical).** `verify_l1_integrity` left `seal_ok=True` when `signature` was empty;
   `report_hash` is unkeyed, so anyone could flip `verdict.status`, recompute the hash, blank the signature and pass.
   An unsigned output now never passes (its claimed `pipeline_version` is unsigned too).
2. **Text a parser reads but the page never paints** (CLEAN before): text outside the page, inside a zero-area clip
   path, in an OFF optional-content layer, or replaced through `/ActualText`. MuPDF's default extraction drops the
   first three, so no rule ever saw them. `raw_layer.py` extracts the raw layer (no clip, all layers on, ActualText
   ignored) and diffs it against the normal extraction → `OFF_PAGE` (3), `CLIPPED_TEXT` (8), `HIDDEN_LAYER_TEXT` (8),
   `ACTUALTEXT_MISMATCH` (8); the hidden text also goes to the injection scan. Print-to-PDF overflow (a line clipped
   at the page edge and repeated on the next page) and words crossing the page edge are not counted. 0 hits on all
   2,484 public PDFs, the labelled set and the clean CSV suite.
3. **Any PDF with an optional-content layer lost its whole text layer.** `get_ocgs()` returns a dict but was read as
   objects (`o.is_on`), the exception was swallowed and `words=[]`: every text-layer rule was skipped (an attacker
   could add a dummy layer to switch them off). Fixed; an extraction failure is now `TEXT_EXTRACTION_FAILED` (3), and
   one failing word no longer drops the rest of the page.
4. **Rotated pages** were judged against rotated pixels with unrotated word boxes (a clean `/Rotate 90` page was
   QUARANTINED with score 17). Stage 2 drops the rotation on its in-memory copy before rendering.
5. **Injection detection** had three different pattern lists matched on raw text, so zero-width splits, fullwidth /
   Cyrillic lookalikes, letter-spacing, hyphenation and synonyms ("ignore prior instructions") passed, and the DOCX
   lists matched `system:` (every "Operating system: Linux"). One module (`app/injection.py`) normalises (NFKC,
   format characters removed, confusables folded, letter-spacing / separators collapsed) and matches one pattern set
   from `config.yaml` (8 strong, 8 weak). DOCX: every story part (footers, footnotes, comments, custom properties),
   runs joined, size-capped reads; only strong hits block. PDF: XMP, bookmarks, annotation title/subject and form
   fields are scanned too.
6. **Weak injection hits were computed and ignored** (`weak_score` unused). Each distinct weak pattern now adds the
   `INJECTION_WEAK` weight (1, capped ×3): one phrase stays CLEAN, two go to REVIEW. Plain `http://` / `mailto:` are
   no longer weak patterns.
7. **Stage 3 downgraded Stage 2 REVIEW to CLEAN** (it kept only QUARANTINE). Stage 3 may escalate, never downgrade.
   Finding severity now comes from the `RULES` registry (a "medium" emitter for a Low rule pushed clean CVs to REVIEW
   in Stage 3).
8. **Dangerous PDF actions passed**: `/URI` to `javascript:` / `file:` / UNC, `/GoToR`, `/GoToE`, `/SubmitForm`,
   `/ImportData`, `/Rendition`, `/Sound`, `/Movie` → `PDF_DANGEROUS_ACTION` (High, blocks).
9. **DOCX active content passed**: remote `attachedTemplate` (NTLM leak), `altChunk`, OLE objects, ActiveX, macros,
   frames, External relationships with a non-web scheme → `DOCX_ACTIVE_CONTENT` (High).
10. **Stage 1 limits came after the work**: page count was checked after reading every page and page size after
    rendering every page at full DPI (a 14,400 pt page = 900 Mpx). Page count, object count (`max_pdf_objects`, was
    unused) and page pixels are checked first; the renderability check renders at 18 dpi.
11. **Zip bombs** were checked by aggregate ratio only (stored noise hid a part that inflates ~900×). Per-entry ratio
    and absolute per-entry / total limits added.
12. **Fail-open paths**: a YARA error returned "no findings" (now High `SCAN_ERROR`); one `ScanFinding` lacked
    `scan_layer` (TypeError); `_finish_batch` returned the original CLEAN output when even the FAILED output could not
    be sealed (now raises); a Stage 4 crash was silent (now rule flag `STRUCTURE_FAILED`).
13. **Cache key** did not include the security policy (the cache is read before scanning): YARA rules, `RULES`
    registry, injection patterns and limits are now part of `parser_build_id`.
14. **Per-word rules**: zero-width only counts INSIDE a word (`Pyt<U+200B>hon`); at a word edge it is an encoding artefact
    (`FORMAT_CHAR_ARTEFACT`, weight 0 — wkhtmltopdf drew U+200B after a mis-decoded colon in 150/300 public CVs, all 28
    earlier REVIEWs on the public set). Bidi overrides (LRO/RLO) `BIDI_OVERRIDE` (3); all format characters stripped
    from word text. Words written entirely in Cyrillic/Greek lookalikes on a Latin page `HOMOGLYPH_WORD` (3). Glyphs
    squeezed by negative `Tc`, `Tz 1` or a squashed matrix `COMPRESSED_TEXT` (4). Squeezed or < 3 pt words never reach
    clean text.
15. **OCR confirmation**: W3 could mark a hidden word visible by a SUBSTRING of the line ("Java" hidden, "JavaScript"
    visible) or by reading near-invisible pixels (#F7F7F7). Whole tokens only; never when contrast < 1.25 or
    alpha < 0.1.
16. **Mismatch weight**: Stage 2 emits `UNCORROBORATED_TEXT_MISMATCH` but `RULES` had only `MISMATCH`, so the score
    silently fell back to 1.0. Registered explicitly at that measured weight (OCR misreads on clean CVs would
    otherwise all go to REVIEW). `NEEDS_OCR` no longer fires on pages where OCR then succeeded.
17. **More evasions caught** (CLEAN before): DIFFERENT words drawn over each other (`OVERLAPPING_TEXT`, 4; fake-bold
    double printing of the same word is not counted) and Hidden / NoView annotations carrying text
    (`HIDDEN_ANNOTATION`, 3; their text is injection-scanned).
18. **False positives on public CVs (print-to-PDF page breaks).** wkhtmltopdf / browsers clip the line crossing a
    page break: the bottom of page N shows its top half (or glyph fragments), the top of N+1 its bottom half
    (descender tails "g", "p", "yp") or a full repeat. The ghost diff called those NOT_VISIBLE and OCR read garbage
    (TEXT_SOURCE), quarantining 4 of 200 sampled public CVs. Duplicated page-break lines are now recognised
    (letters, spacing ignored, of the neighbouring page's band): fragments / repeated copies are dropped
    (`PAGE_OVERFLOW_CLIPPED`, weight 0, text still injection-scanned) or exempted from the visibility / OCR judgement.
    Real words in the band that do NOT repeat the neighbouring page are judged as before (a white payload at the page
    bottom is still NOT_VISIBLE). Zero-width after a mis-decoded UTF-8 lead byte (Â Ã â ï) is an artefact, not a split.
19. **An empty OCR read was evidence.** A W3 line whose crops all came back empty got a scope anyway, so all its words
    became TEXT_SOURCE (High) — one unreadable table line quarantined a clean public CV. Such a line now gets no scope
    (`lines_unread` in the tier stats); its words keep their W0 + W1 witnesses.

### OCR / Stage 2 performance
- PaddleX probed the model hosters over the network on every start (slow, fails air-gapped):
  `PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK` is set; models load from the local cache.
- W3: crops are recognised in aspect-ratio order (a batch pads to its widest crop) with `cpu_threads` = cores;
  SAMPLED (unflagged) lines are recognised on a ≤ 150 pt window of consecutive words instead of the whole line
  (the sample was 90 % of all crops); weight-0 evidence no longer selects lines; the second-look OCR goes through the
  shared service (one model copy, timeout, circuit breaker).
- `covering_shape` checks shape overlap with floats before the paint-order lookup.
- The 2.0 taxonomy is cached by file mtime (it was parsed 4–5 times per upload).

### Structure (Stage 4)
- **Right-aligned dates formed a phantom column** (legacy XY-cut): every date was read after the page and entries had
  no dates. A column candidate whose right side is mostly date ranges, or that leaves < 12 % of the text on a side,
  is rejected.
- **Entry parsing rewritten**: the 1–2 short lines above a date line and the text after the date are candidates;
  role vs organisation is decided by a role / organisation lexicon (not position: "Software Engineer, Acme Corp" gave
  org = "Software Engineer"); date-first entries take their header from the following lines; locations and the
  dataset placeholder "City, State" are dropped. Wrapped heading continuations are not entry headers.
- **Education**: degree-first layouts stored the degree as institution; degree / institution are classified by
  lexicon, dates and years are stripped, graduation year kept as `end`.
- **Headings**: an alias followed by any words opened a section ("Contact Center Representative" → contact,
  "Experience with SQL Server" → experience); now only an allowed suffix or another alias may follow, and job-title
  words never make a heading. NFKC + format characters removed before matching. ~40 aliases added (Accomplishments,
  Highlights, Summary of Qualifications, Work/Career/Employment History, Training, Courses, Affiliations,
  Additional Information …); "qualifications" now maps to skills. Every Skills section is read, not only the first.
- **Dates**: explicit month list ("Marketing 2019" / "Junior 2018" were month dates), "Since 2017", "Till Date",
  "to date", "onwards", `03-2018`, `Jan2019`, `--`, `~`, U+2010–2212 separators.
- **Denial of service**: the "Present" pass was super-quadratic (51 KB > 40 s) — now one `find` per interval and a
  bisect; `EMAIL_RE` was quadratic on long runs (anchored, bounded); gutter scan bounded to 2,000 probes; date cache
  bounded; `•` bullets are no longer "technology" lines.

### Normalisation (Stage 5)
- Taxonomy 1.x had 10 tech skills (median unmapped rate 1.0 on the public set) and over-broad aliases (`container` →
  docker, `ai` → ML, mysql/postgres/sqlite → sql). Taxonomy 2.0.0: 358 curated skills across tech, data, finance,
  sales, HR, operations, engineering, healthcare and soft skills, specific aliases only, generated by
  `scripts/build_taxonomy.py` (rejects an alias used by two skills). Exact lookup is an index; fuzzy matching only for
  tokens ≥ 4 characters; the whole-document fallback ignores 1–2 letter aliases and everyday words.

### Measurements (details: `docs/benchmarks/2026-11-30-adr046.md`)
- CSV suite (120 clean + 48 attacked resumes): 0 false positives; 16 / 16 techniques detected (11 / 16 before);
  jobs COMPLETE 0 → 85.3 %, titles 0 → 89.4 %, institutions 0 → 93.1 %, skills mapped 17 → 72 %; Stage 2
  4.51 → 1.06 s/page.
- Hand-built attack PDFs: 30 / 30 at or above the expected outcome.
- Public PDFs: 50 / 50 CLEAN on `resume_test_run.py` (29 non-CLEAN before); 200 / 200 CLEAN on a random sample;
  Stage 2 1.33 s/page; the raw-layer checks fire on 0 of 2,484.
- Labelled set: 1.0 on every field. Tests: 539 collected, 529 passed, 10 skipped.
- Not re-measured: the local 66-CV corpus (no longer on the machine).

---

## Decision ADR-047: Real-life resumes — image intake, OCR text extraction, segmentation, result UI — pipeline_version 1.6.0

**Status:** Implemented (2026-12-01)
**Test set:** `43_Test_Resumes/` — 43 real-life resumes supplied by the owner (local, git-ignored, never committed).
All 43 are one-page PDFs wrapping a single scanned / photographed image with **no text layer** (page sizes
216×308 pt … 1786×2526 pt; 7 near-identical copies of one sample template). Ground truth was hand-labelled per
document (name, email, phone, section headings, jobs, education, skills) into `.r43_labels/` (git-ignored) and scored
with `scripts/eval/real_eval.py` (aggregates only; per-document output carries no extracted text).

### Findings on the 1.5.0 baseline
Name 45 %, email 70 %, phone 82 %, section recall 83 %, jobs found 65 % / complete 45 %, institutions 82 %; Stage 2
12.7 s/page. Under CPU load the 30 s OCR budget expired, the circuit breaker opened and the following scans got no
OCR at all (36 / 43 in one run).

### Stage 1 — intake
- **Images accepted** (`.png .jpg .jpeg .tif .tiff .bmp`, magic-byte checked): `stages/s1_image.py` decodes with
  Pillow under the `max_pixels` budget (its decompression-bomb guard set to the same bound), applies EXIF orientation
  (phone photos), limits frames to `max_pages`, rejects images under 300 px, and RE-ENCODES the pixels into a new
  PDF (metadata, ICC, appended data never survive). Page size from the image DPI when plausible (100–600), else the
  width is fitted to A4. The upload's sha256 stays the original image's.

### Stage 2 — OCR text extraction
- **Typography for OCR text** (`ocr_typography.py`): each OCR line gets an estimated size (line height × 0.72) and
  bold (ink coverage ≥ 1.3 × the page median, or a saturated colour on a mostly black page). Scans used to reach
  Stage 4 with size / bold = None.
- **One record per word** (`_ocr_box_to_words`): an OCR line was ONE word record; words now carry their x-range
  (character offset), the line's typography and an `ocr_line` id (skills get word ids; Stage 4 can see box breaks).
- **Size snapping / bold threshold**: line heights within ±20 % of the page median are the body size (a 0.5 pt
  estimate difference made skill grids a "larger" heading style); bold needs ink ≥ 1.5 × the page median. Raw
  measurements stay on each OCR line, so the decision is re-tunable without re-running OCR.
- **OCR budget scales with the image** (`ocr_timeout_for`: `ocr_timeout` per ~1.5 Mpx, ≤ 6×), and `warm_up()`
  runs one tiny inference per model so the first document does not pay oneDNN set-up inside its budget.

### Stage 4 — section segmentation
- **Margin headings**: a heading in a left margin on the body's baseline ("SKILLS   Python, SQL …") is split off its
  line (wide gap, or a smaller gap at an OCR box break, when the left part is a heading by alias or a short
  ALL-CAPS label). A left "column" made of such labels is a margin, not a column (it used to be read first, putting
  every heading before every body line).
- **Heading text must read like a heading**: no-alias headings start with a capital, are ≥ 75 % capitalised words and
  not comma lists (OCR typography estimates had promoted body fragments). The heading alias signal now uses the same
  strict rule as section naming; **fuzzy alias matching** (ratio ≥ 88, ≤ 4 words) handles OCR misreads
  ("EXPERlENCE", "Educat1on"). +12 aliases (Strengths, Capabilities, Portfolio, Honor Societies, Qualifications
  Profile …).
- **Local columns**: a column gutter that exists only over part of a page (a two-column skills grid inside a
  one-column resume) splits columns only within its own vertical band, and that band is placed in reading order at
  its own position. Before, the whole page became two columns and the right-hand grid items were read after the
  last section. A margin split also needs the body after the gap to start where ≥ 4 other lines start.
- **List sections**: inside Skills / Languages / Interests / Certifications a short no-alias "heading" (a skill name,
  a category such as "Technical") is a sub-heading, not a new section.
- **Entry headers stay in their section**: inside Experience / Education / Projects …, a no-alias heading that reads
  like an entry (role / employer / degree words, or a date within 3 lines) becomes a level-2 child instead of a new
  "other" section.

### Stage 4 — content extraction
- **Name** (candidates taken by POSITION on page 1, not reading order; a name set on two stacked lines is joined):
  the largest name-shaped text near the top — a whole line or the leading words of a line that goes on
  with an address / title; middle initials, hyphens, apostrophes allowed; job titles and headings never names.
- **Email / phone**: phone numbers never span a line break (a ZIP code was glued on) and may open with "(";
  addresses lose OCR glue in front ("(555)123-4567-jane@…"), "@@" and "jane@mail,com" are repaired; emails are
  lower-cased.
- **Jobs**: when a section has no dated entry (dates absent or missed by OCR), entries are built from header lines
  (role lexicon / heading or bold lines + the next short line); OCR bullet glyphs (Ø ➢ ❖ ■ ► »…) are bullets;
  "Company -City, ST" splits with one-sided dash spacing; body sentences are never a title or employer.
  A heading inside an entry section that carries a separator or a comma ("Wells Fargo - Dallas, TX") is an entry
  header. OCR bullet glyphs (− . Ø …) are stripped from skill items.

### Result UI (frontend)
- **Profile** tab (default): verdict in plain language with the reasons that drove it (`lib/explain.ts`), a scan /
  OCR notice, candidate card, experience timeline, education, skills (taxonomy-matched vs kept as written),
  sections found.
- **Document** tab: page previews (`GET /jobs/{id}/pages`, `/jobs/{id}/pages/{n}.png`, rendered at completion, kept
  in memory with the job, never persisted, none for refused uploads) with sections and entries drawn on the page.
- Landing page explains the three checks; uploads accept images; "New upload" from the result screen.

### Measurements (details: `docs/benchmarks/2026-12-01-adr047.md`)
- 43 real resumes (all scans): name 45 → 100 %, email 70 → 92 %, phone 82 → 95 %, section recall 83 → 93 %
  (precision 99 %), jobs found 65 → 87 %, complete 45 → 62 %, institutions 82 → 91 %, skills 75 → 81 %; 43 / 43 OCR'd
  (36 / 43 got no OCR in a 1.5.0 run under CPU load).
- No regression on born-digital files: CSV suite 120 / 120 CLEAN, 16 / 16 attacks, jobs found 96 → 98 %; 30 / 30
  attack PDFs; labelled set 1.0; 50 / 50 public PDFs CLEAN. Tests: 554 collected, 544 passed, 10 skipped.
- Not improved: Stage 2 on full-page scans stays ~13 s/page (recognition cost is linear in line width on CPU).

---

## Decision ADR-048: Open issues from the ADR-046 / ADR-047 registers resolved — pipeline_version 1.6.1

**Status:** Implemented (2026-12-01)
**Scope:** `stages/docx_text.py`, `stages/s3_govern.py`, `stages/s5_normalise.py`, `stages/s2_verify/__init__.py`,
`stages/s2_verify/ocr_service.py`, `app/circuit_breaker.py`, `app/security.py` (new), `app/main.py`, `app/jobs.py`,
`stages/s4_structure.py`, `config/config.yaml`, frontend `lib/api.ts` / `lib/sse.ts`, tests
(`tests/test_adr048_open_issues.py`, 12).

Each item was re-verified against the code before it was fixed.

1. **DOCX text hidden through a STYLE was clean text.** Only direct run properties were read. Effective properties
   now resolve document defaults < paragraph-style chain < character-style chain < direct properties (`w:basedOn`
   followed, cycles ignored): `w:vanish` / white / tiny set on a style is `HIDDEN_TEXT` / `LOW_CONTRAST` / `TINY_FONT`.
2. **DOCX textbox text was read up to three times** (inside the parent paragraph, as its own paragraph, and from the
   VML `mc:Fallback` copy) - skills were inflated. Read once. Footers are now part of the clean text; parts are read
   with a size cap.
3. **Stage 3 dropped the stronger of two findings with the same rule id** (first one won, so a Stage 1 High lost to a
   Stage 2 Low): the higher severity is kept. Rules with no finding took "Medium"; they take the `RULES` registry
   severity. Review / quarantine thresholds are read from the current config (were bound at import).
4. **The seal depended on the verifier's config.** The content tree was hashed only when
   `structure_content_tree_enabled` was on at verification time, so toggling the flag broke earlier seals or left a
   present tree unsigned. It is hashed when present (Stage 4 builds it only with the flag on).
5. **`INVISIBLE_RENDER_MODE` could never fire** (the render mode was read from span flags, which do not carry it).
   Words drawn with render mode 3 / 7 are now marked from the text trace.
6. **Config keys that did nothing:** `ocr_circuit_failure_threshold` / `ocr_circuit_open_seconds` now configure the
   OCR circuit breaker (it hard-coded 3 / 30); `ocr_batch_enabled: false` now switches OCR off (documented for
   `--no-ocr` runs, read nowhere); `cdr_dpi` and `suspicious_score` are marked unused / legacy in `config.yaml`.
7. **Numeric date ranges mixed day/month orders** ("12/31/2019 - 01/05/2020" gave 2019-12-31 and 2020-05-01): one
   order per range, decided by the side with a component > 12 (else DMY as before).
8. **Line building was quadratic** (every word compared with every band of every page): bisection over the page's
   bands, same band chosen.
9. **API** (outside the sealed pipeline): optional API key (`EGCA_API_KEY`; header `X-API-Key`, or `api_key` query
   parameter for GET where browsers cannot add headers; unset = open for local development); `upload_id` restricted
   to 1-64 `[A-Za-z0-9._:-]` (it becomes the version owner); uploads rate-limited per client
   (`upload_rate_per_minute`, 30); at most `max_concurrent_jobs` (2) pipelines at once, each within
   `job_timeout_seconds` (900); `/audit/log` masks original file names. The frontend sends `VITE_API_KEY` when set.

**Still open (by design / needs a decision):** seal canonicalisation changes (NFC on serialised JSON, `default=str`,
NaN, no domain tag in the seal payload) alter every hash and need a versioned migration; authentication beyond a
shared key (users / roles) is a product decision; a deterministic check for glyph-remapped fonts; scanned-page OCR
speed (~13 s/page on CPU).

### Measurements
No regression: CSV suite 120 / 120 CLEAN, 16 / 16 attacks (section recall 99.3 → 100 %, titles 90.0 → 91.2 %, jobs
complete 85.3 → 85.9 %); 30 / 30 attack PDFs; labelled set 1.0; 50 / 50 public PDFs CLEAN; 43 real resumes unchanged
(all scans). Tests: 566 collected, 556 passed, 10 skipped.
