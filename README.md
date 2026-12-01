# EGCA Phase 1

## Title + one line
Phase 1 turns a resume or JD PDF into verified, normalised, signed, traceable data. It does not judge candidates.

## Principles
Copy what the page shows; every item traces to page + bbox; no AI writes any data; hidden text is flagged, never deleted.

## Pipeline
one line per stage (Intake, Verify, Govern, Structure, Normalise). Stage 1 Intake now includes a synchronous 4-stage malware scan + CDR pipeline (magic-byte → zip-bomb → yara → CDR) that produces a SanitizedArtifact safe for OCR/LLM consumption.

## Scanner (Stage 1, Section 5.2)
Conditional scanner pipeline applied to every upload with 4 edge case fixes:

1. **Magic-Byte Check** — rejects spoofed extensions / non-PDF & non-DOCX binaries
2. **Encryption Check** — rejects password-protected/corrupt PDFs (422) before YARA can't see inside
3. **Zip-Bomb Guard** — rejects recursive/oversized DOCX archives & path traversal
4. **yara-python scan** — refined severity: High (/JS, /JavaScript, /AA, /Launch, /RichMedia, /EmbeddedFile, /XFA, VBA macros, DDEAUTO; PDF keys confirmed in decompressed object dictionaries) → BLOCKED; /OpenAction is Informational; Medium (/Metadata, /AcroForm, /Annotations, external links, DOCX custom props) → targeted sanitization
5. **Structural Parse Check** — pikepdf/pymupdf for PDF, defusedxml for DOCX; runs even on no-findings branch; corrupt files → BLOCKED
6. **CDR Reconstruction (conditional)** — applied ONLY when YARA Medium findings exist; clean files skip CDR entirely, preserving text layer for Stage 2 fast path

Output: `SanitizedArtifact` (sha256, raw_sha256 immutable hash, file_type, sanitized_bytes, findings, cdr_applied, cdr_method). When `cdr_applied=False`, the original text layer is preserved for fast-path extraction in Stage 2. Raw bytes stored separately for audit/forensics.

## Verify flow
fast path (PyMuPDF rules, Ghost Diff, contrast) vs OCR path (the 4 triggers from step 3.7). Stage 3 pre-gate/post-gate consume Stage 1 scan findings for suspicion rating.

## Quick start
```bash
# Requirements
uv sync

# Init DB (requires local PostgreSQL)
psql -c "CREATE DATABASE egca;"
python scripts/init_db.py

# Set env
echo 'DATABASE_URL=postgresql://postgres:postgres@localhost:5432/egca' > .env
echo 'SEAL_KEY=$(python -c "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; import base64; print(base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode())">' >> .env

# Run server
uv run app/main.py

# Run tests
uv run pytest

# Run benchmark
python scripts/benchmark.py
```

## Config

Every key, with its default, is in the generated table at the end of this file
([Configuration (generated)](#configuration-generated)). It is regenerated from `app/config.py` with
`PYTHONPATH=. python scripts/docs/config_table.py --write`; a test keeps `Config()` equal to `config/config.yaml`.

## Output: Phase1Output fields and the 3 statuses

| Field | Description |
|-------|-------------|
| sections | Detected document sections |
| tokens | Verified word records in reading order |
| verdict.status | CLEAN / REVIEW / QUARANTINE |
| verdict.score | Weighted rule score |
| verdict.rules | List of rule IDs that fired |
| verdict.reasons | Human-readable reasons |
| versions | pipeline_version, rules_version |
| timings_ms | Per-stage timing in ms |
| prev_hash | sha256 of previous file |
| report_hash | sha256 of canonical output |
| signature | Ed25519 signature |

**3 statuses:**
- **CLEAN** — no issues found
- **REVIEW** — weighted score above threshold, no strong injection
- **QUARANTINE** — strong injection detected or fatal error

## Project layout
```
EGCA WORKING/
├── config/              ← config.yaml, taxonomy.yaml
├── app/                ← main.py, config.py, schemas.py, db.py, seal.py, pipeline.py, scanner.py, verifier.py, jobs.py, hash.py, log.py, circuit_breaker.py, observability.py
├── stages/             ← s1_intake.py, s2_verify/ (rules, render, ocr, verdict, ocr_gate, ocr_service, injection_scanner, text_extractor), s3_govern.py, s3_govern_services.py, s4_structure.py, s5_normalise.py
├── frontend/           ← React + TypeScript + Tailwind UI (Vite, port 5173)
│   ├── src/components/ ← UploadIcon, FileCard, StageTracker, ResultView, AuditLog, LabelBadge, EmptyState, ErrorState, ProgressBar.tsx
│   ├── src/store/      ← useJobStore.ts (Zustand)
├── tests/              ← conftest.py, test_pipeline.py, test_s1_intake.py, test_s2_verify.py, test_s3_govern.py, test_s4_structure.py, test_s5_normalise.py, test_scanner.py, test_seal.py, test_log_chain.py, test_verifier.py, benchmarks/
├── scripts/            ← init_db.py, benchmark.py, setup_docker_postgres.sh
├── .env.example
├── pyproject.toml
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.js
│   └── src/
│       ├── main.tsx, App.tsx, index.css
│       ├── components/   ← UploadIcon, FileCard, StageTracker, ResultView, AuditLog, LabelBadge, EmptyState, ErrorState
│       ├── lib/          ← api.ts, sse.ts
│       ├── store/        ← useJobStore.ts (Zustand)
│       ├── types/        ← index.ts
│       └── utils/        ← format.ts, labels.ts
├── checkpoints/        ← stage*.md checkpoint logs
└── README.md
```

## Results
See test output from step 7. Performance varies with hardware and PDF content. Fast path (no OCR) typically under 1 s per resume; OCR path depends on model download and page count.

## Limitations
- Stage 4.2 latest-version check and Stage 4.3 job-open check — **RESOLVED** (ADR-029): `VersionCheckService` and `JobOpenCheckService` wired with HTTP adapters + circuit breaker in `stages/s3_govern_services.py`
- Non-PDF (DOCX/TXT) → REVIEW parity: non-PDF files skip Stage 2 verify and route to Stages 3-5 via sanitized text (REVIEW tier, synthetic provenance)
- Content tree (§8.9): extracted behind `structure_content_tree_enabled` (on in config.yaml), attested via `structure_record_root` and `report_hash`, rendered in the "Content Tree" tab
- /OpenAction informational only (not blocked): YARA `/OpenAction` maps to Informational severity; stripped by CDR for Medium findings, never quarantines on its own
- Capped scoring: M2-M5 manipulation flags can lift CLEAN→REVIEW but never QUARANTINE alone (no false QUARANTINE from formatting)
- Async job path: `/upload` creates a background job with SSE events (`/jobs/{id}/events`); `/phase1` runs inline
- OCR timeout/circuit breaker: 3 failures → 30s open → text-layer fallback; `ocr_timeout` defaults to 30s
- Thresholds tuned on synthetic fixtures only; real-world performance may vary
- Remapped-glyph risk in fast mode (text with custom fonts may not be detected)
- Personal-data retention: resumes stored in audit log; TTL cleanup recommended via `python scripts/init_db.py --cleanup`
- PaddleOCR model download required for OCR path (first run may be slow)
- CDR PDF reconstruction renders at 200 DPI which may increase file size for image-heavy documents; text layer is destroyed (image-only output)

## Frontend (React + TypeScript + Tailwind)
The UI lives in `frontend/` and calls the FastAPI backend directly (no proxy) on `http://localhost:8000`.

### Tech stack
- Vite + React 18 + TypeScript
- Tailwind CSS (colorblind-safe brand/ink/rose/emerald/amber/purple/blue scales)
- Zustand state store (`useJobStore`)
- SSE for live per-sub-task events (`EventSource`)
- CORS enabled on backend for `http://localhost:5173`

### Run
```bash
# Backend (one terminal)
DATABASE_URL=postgresql://postgres:password@localhost:5432/egca SEAL_KEY=... \
  PYTHONPATH=. .venv/bin/python -m uvicorn app.main:app --port 8000

# Frontend (another terminal)
cd frontend
npm run dev        # http://localhost:5173
npm run build      # production build (dist/)
```

### Three phases
- **IDLE** — centered upload icon/dropzone only
- **PROCESSING** — left `FileCard` (name, size, type, SHA-256 copy, progress, cancel) + right sticky live stage tracker (5 stages × sub-tasks, pending→running→done/failed with ms, expandable output preview)
- **COMPLETE** — full-width results with tabs (Summary, Sections, Fields, Tokens, Structure, Audit Log, Raw JSON); inferred-info labels with provenance/status colors + legend
- **ERROR** — failed stage + reason + retry

### API endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/upload` | POST | Accept file, start pipeline job, return `job_id` |
| `/jobs/{id}/events` | GET | SSE stream of per-sub-task events |
| `/jobs/{id}/result` | GET | Final `Phase1Output` |
| `/audit/log` | GET | Append-only audit log chain + `chain_verified` |

### Config additions

See [Configuration (generated)](#configuration-generated).

## Test Count
**566 tests** collected (2026-12-01, ADR-048): 556 passed, 10 skipped without a test DB, 0 failed; the
Postgres-marked tests pass with `TEST_DATABASE_URL` pointing at a `*_test` database. Reference environment:
Python 3.11 + `uv sync` (PaddleOCR 3.4.1 / Paddle 3.2.2). Run locally on Linux with `scripts/dev.sh`; status and
measurements in `PROGRESS_REPORT.md`. Suites: `scripts/eval/real_eval.py` (hand-labelled real resumes, local only),
`scripts/eval/csv_suite.py` (resumes rendered from `resume_data.csv` + 16 attack techniques),
`scripts/eval/attack_pdfs.py` (30 hand-built evasion cases), `scripts/eval/eval_labelled.py` (20 synthetic CVs).
Uploads: PDF, DOCX, TXT and images (PNG, JPEG, TIFF, BMP; converted to PDF at intake). Set `EGCA_API_KEY` to
require an API key (header `X-API-Key`; the frontend sends `VITE_API_KEY`); unset = open, for local development.

```bash
# Postgres-marked tests run only against a database whose name ends in _test (tests/pg_guard.py)
TEST_DATABASE_URL=postgresql://postgres:password@localhost:5432/egca_test PYTHONPATH=. .venv/bin/pytest
```

## Configuration (generated)

<!-- config-table:start -->
| Key | Default | Notes |
|---|---|---|
| `pipeline_version` | 1.6.1 | 1.6.1: ADR-048 open issues (DOCX styles, Stage 3 merge, hash scope, render mode, API guard); 1.6.0: ADR-047 real-life resumes (image intake, OCR typography, margin headings, entry fallback); 1.5.0: ADR-046 hardening (raw-layer diff, injection normalisation, taxonomy 2.0, entry parsing); 1.4.1: ADR-045 fixes (punctuation kept, letter-spacing, furniture, gutter header); 1.4.0: ADR-043 Phase C; 1.3.0: ADR-041 Phase A |
| `rules_version` | 1.1.0 |  |
| `dpi` | 150 |  |
| `max_bytes` | 10000000 |  |
| `max_pages` | 10 |  |
| `max_pixels` | 50000000 |  |
| `max_compression_ratio` | 100 |  |
| `max_zip_entries` | 10000 |  |
| `max_pdf_objects` | 100000 |  |
| `scan_enabled` | true |  |
| `scan_engine` | yara+cdr |  |
| `scan_poll_interval` | 5 | DEPRECATED: scanner runs synchronously in Stage 1 |
| `scan_max_attempts` | 5 | DEPRECATED: scanner runs synchronously in Stage 1 |
| `cdr_dpi` | 200 | UNUSED since targeted CDR (ADR-041 A5): full-page rasterising CDR is not called |
| `cdr_reconstruct_pdf` | true |  |
| `cdr_reconstruct_docx` | true |  |
| `contrast_min` | 1.5 |  |
| `min_ink` | 0.02 |  |
| `ghost_diff_threshold` | 40 |  |
| `ocr_margin` | 4 |  |
| `iou_threshold` | 0.3 |  |
| `fuzzy_threshold` | 85 |  |
| `weights` | (dict, 15 entries - see config.yaml) |  |
| `suspicious_score` | 5.0 | LEGACY: not used by any verdict (quarantine_threshold decides); kept for parser_build_id parity |
| `review_threshold` | 2.0 |  |
| `quarantine_threshold` | 5.0 |  |
| `audit_rate` | 0.05 |  |
| `injection` | (dict, 2 entries - see config.yaml) |  |
| `tiny_font_max_pt` | 6.0 |  |
| `structure_layout_enabled` | true |  |
| `heading_size_ratio` | 1.2 |  |
| `gap_ratio` | 1.5 |  |
| `structure_proposer_enabled` | false |  |
| `structure_content_tree_enabled` | true |  |
| `structure_flags_feed_verdict` | false | P2: M1-M5 / R8 / R9 may lift CLEAN->REVIEW (never QUARANTINE) |
| `proposer_agreement_threshold` | 0.8 | P2: proposer agreement gate (Jaccard) |
| `normalise_jd_enabled` | false |  |
| `negative_pairs` | (list, 5 entries - see config.yaml) |  |
| `verifier_enabled` | false | default off (matches Config default); turns on L1-L3 per upload |
| `max_concurrent_pages` | 4 |  |
| `db_pool_min_size` | 2 |  |
| `db_pool_max_size` | 10 |  |
| `db_query_timeout` | 10 |  |
| `metrics_enabled` | true |  |
| `tracing_enabled` | false |  |
| `log_format` | json |  |
| `log_level` | INFO |  |
| `version_service_enabled` | false |  |
| `version_service_url` |  |  |
| `version_service_timeout` | 5 |  |
| `job_service_enabled` | false |  |
| `job_service_url` |  |  |
| `job_service_timeout` | 5 |  |
| `near_dup_service_enabled` | false |  |
| `near_dup_service_url` |  |  |
| `near_dup_service_timeout` | 5 |  |
| `circuit_failure_threshold` | 3 |  |
| `circuit_open_seconds` | 60 |  |
| `ocr_timeout` | 30 |  |
| `ocr_audit_min_one_page` | false | ADR-042 B4: fallback flag kept one release (W2+W3 replace the audit page) |
| `ocr_tiered_witness` | true | ADR-042: W2 text detection on every page + W3 targeted line recognition |
| `ocr_sample_lines_per_page` | 8 | ADR-042 W3: sha256-keyed sample of K lines per page |
| `ocr_det_model` | PP-OCRv5_mobile_det | ADR-042 W2 model |
| `ocr_rec_model` | en_PP-OCRv5_mobile_rec | ADR-042 W3 model |
| `unified_scoring` | false | ADR-039 P2-13: Stage 3 scores with the Stage 2 RULES weights (default off) |
| `structure_segmentation` | blocks | ADR-043: blocks (layout -> heading styles -> sections) / lines (legacy) |
| `column_gutter_detection` | false | ADR-039 P3-21: per-page vertical-whitespace gutter columns (default off) |
| `allowed_extensions` | (list, 9 entries - see config.yaml) | ADR-041 A1: Stage 1 extension allowlist |
| `structure_margin_pt` | 40.0 | ADR-041 A6: F4 margin (real page sizes) |
| `structure_max_pt_per_char` | 15.0 | ADR-041 A6: F5 character-spacing limit |
| `job_ttl_seconds` | 3600 | ADR-039 P3-17: evict finished in-memory jobs after this many seconds |
| `max_concurrent_jobs` | 2 | pipelines running at once; further uploads wait |
| `job_timeout_seconds` | 900 | a job running longer fails with "timeout" |
| `upload_rate_per_minute` | 30 | uploads per client address per minute (0 = off) |
| `ocr_circuit_failure_threshold` | 3 |  |
| `ocr_circuit_open_seconds` | 30 |  |
| `ocr_batch_enabled` | true | false = OCR off (every OCR call unavailable; scans go to REVIEW) |
| `ocr_second_look_enabled` | true | ADR-038: re-OCR crops of lines the full-page OCR missed |
| `ocr_second_look_max_regions` | 20 |  |
<!-- config-table:end -->
