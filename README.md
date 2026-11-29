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
4. **yara-python scan** — refined severity: High (/JS, /JavaScript, /OpenAction, /AA, /Launch, /RichMedia, /EmbeddedFile, /XFA, VBA macros, DDEAUTO) → BLOCKED; Medium (/Metadata, /AcroForm, /Annotations, external links, DOCX custom props) → targeted sanitization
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
| Setting | Default | Description |
|---------|---------|-------------|
| dpi | 150 | Render DPI |
| max_bytes | 10000000 | Max file size (10 MB) |
| max_pages | 10 | Max pages per PDF |
| max_pixels | 50000000 | Max render pixels per page |
| max_compression_ratio | 100 | ZIP bomb compression ratio threshold |
| max_zip_entries | 10000 | Max ZIP entries per DOCX |
| scan_enabled | true | Enable malware scanning |
| scan_engine | yara+cdr | Scanner engine (yara+cdr) |
| cdr_dpi | 200 | CDR render DPI for PDF |
| cdr_reconstruct_pdf | true | Apply CDR to PDF files |
| cdr_reconstruct_docx | true | Apply CDR to DOCX files |
| contrast_min | 1.5 | WCAG contrast threshold |
| min_ink | 0.02 | Min ink share for NOT_VISIBLE |
| suspicious_score | 5.0 | Review threshold for suspicion rating |
| review_threshold | 2.0 | Review threshold for suspicion rating |
| quarantine_threshold | 5.0 | Quarantine threshold for suspicion rating |
| audit_rate | 0.05 | Audit sample rate |
| pipeline_version | 1.0.0 | Pipeline version |
| rules_version | 1.0.0 | Rules version |
| ocr_timeout | 30 | Seconds per OCR call |
| ocr_circuit_failure_threshold | 3 | OCR circuit breaker failure threshold |
| ocr_circuit_open_seconds | 30 | OCR circuit breaker open duration |
| ocr_batch_enabled | true | Enable batch OCR mode |
| structure_layout_enabled | true | Enable line-based structure detection (ADR-020) |
| structure_proposer_enabled | false | Enable §8.7 proposer agreement gate |
| structure_content_tree_enabled | true | §8.9 content tree extraction; rendered in the UI "Content Tree" tab |
| normalise_jd_enabled | false | Enable JD track value normalisation |
| negative_pairs | [[java,javascript],[c,csharp]] | Negative-pair blocklist |
| verifier_enabled | false | Enable independent verifier L1-L3 per upload (ADR-025, ADR-036) |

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
| Setting | Default | Description |
|---------|---------|-------------|
| `structure_layout_enabled` | true | Enable line-based structure detection (ADR-020) |
| `structure_proposer_enabled` | false | Enable §8.7 proposer agreement gate |
| `structure_content_tree_enabled` | true | §8.9 content tree extraction; rendered in the UI "Content Tree" tab |
| `normalise_jd_enabled` | false | Enable JD track value normalisation |
| `negative_pairs` | [[java,javascript],[c,csharp]] | Negative-pair blocklist |
| `verifier_enabled` | false | Enable independent verifier L1-L3 per upload (ADR-025, ADR-036) |
| `structure_flags_feed_verdict` | false | Stage 4/5 flags may lift CLEAN→REVIEW (never QUARANTINE) (ADR-037) |
| `proposer_agreement_threshold` | 0.8 | Proposer agreement gate, Jaccard over section names (ADR-037) |
| `ocr_second_look_enabled` | true | Re-OCR crops of lines the full-page OCR missed (ADR-038) |
| `ocr_second_look_max_regions` | 20 | Max second-look crops per document (ADR-038) |

## Test Count
**383 tests** (383 passed, 0 skipped with a reachable DB).

```bash
DATABASE_URL=postgresql://postgres:password@localhost:5432/egca PYTHONPATH=. .venv/bin/pytest
```