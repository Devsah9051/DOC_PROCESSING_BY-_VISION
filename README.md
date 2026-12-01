# EGCA Resume Intake Pipeline: Implementation Reference

> **Scope of this document.** It describes what the code at commit `3701c56` (pipeline version 1.6.1) actually does. The source of truth is the code and its executed behaviour. It is not based on the ADRs, the progress reports or the target-architecture documents.
>
> Line references use the format `file:line`. Every one was read from the source with `cat -n`, `sed -n` or `grep -n` while this document was being written.
>
> When something could not be confirmed, the document says so. Planned or documented features that the code does not implement are marked as such.

---

## Table of contents

1. [Title](#1-title)
2. [Overview](#2-overview)
3. [Problem statement](#3-problem-statement)
4. [Objectives (as implemented)](#4-objectives-as-implemented)
5. [Architecture](#5-architecture)
6. [Directory structure](#6-directory-structure)
7. [Technologies](#7-technologies)
8. [End-to-end pipeline](#8-end-to-end-pipeline)
9. [Stage 1: Intake](#9-stage-1-intake)
10. [Stage 2: Visual-witness verification](#10-stage-2-visual-witness-verification)
11. [Stage 3: Governance gates](#11-stage-3-governance-gates)
12. [Stage 4: Structure, and Stage 5: Normalise and seal](#12-stage-4-structure-and-stage-5-normalise-and-seal)
13. [Model architecture and usage](#13-model-architecture-and-usage)
14. [Input data](#14-input-data)
15. [Preprocessing](#15-preprocessing)
16. [Inference](#16-inference)
17. [Postprocessing](#17-postprocessing)
18. [Filtering and rejection mechanisms](#18-filtering-and-rejection-mechanisms)
19. [Thresholds and decision rules](#19-thresholds-and-decision-rules)
20. [Scoring](#20-scoring)
21. [Fusion](#21-fusion)
22. [Intermediate outputs](#22-intermediate-outputs)
23. [Final outputs](#23-final-outputs)
24. [End-to-end data flow](#24-end-to-end-data-flow)
25. [Execution instructions](#25-execution-instructions)
26. [Configuration](#26-configuration)
27. [Dependencies: declared vs imported](#27-dependencies-declared-vs-imported)
28. [Error handling](#28-error-handling)
29. [Limitations and technical findings](#29-limitations-and-technical-findings)
30. [Unverified behaviour](#30-unverified-behaviour)
31. [File-to-function reference](#31-file-to-function-reference)
32. [Conclusion](#32-conclusion)

---

## 1. Title

**EGCA: a resume intake, tamper-detection, structuring and normalisation pipeline.** It uses a visual OCR witness and produces a signed, hash-chained audit record.

- Backend: Python 3.11 and FastAPI (`app/`, `stages/`).
- Frontend: React, Vite, Tailwind and zustand (`frontend/`).
- Database: PostgreSQL 16 (`docker-compose.yml`).
- Pipeline version: `1.6.1` (`app/config.py`, field `pipeline_version`).

## 2. Overview

The system accepts one resume file at a time. Supported types are PDF, DOCX, TXT, and the images PNG, JPEG, TIFF and BMP; images are converted to a PDF. Each file passes through this pipeline:

1. **Stage 1, Intake.** Sniffs the file type and checks size, page and pixel limits. Converts images to PDF. Runs a malware and active-content scan (YARA rules plus structural checks). Looks up the result cache and registers the file version.
2. **Stage 3, pre-gate.** Version fencing and job-state checks. In the default configuration both checks are null services that always pass.
3. **Stage 2, Verify (PDF only).** Extracts the text layer, renders each page, and compares what the text layer claims with what is visibly painted. The comparison uses a ghost-diff render, WCAG contrast, and pretrained PaddleOCR detection and recognition as a "visual witness". Each word is classified, rule flags are emitted, and a weighted verdict is computed.
4. **Stage 3, post-gate.** Consolidates all findings, re-scores them by severity, and decides whether the document proceeds or is quarantined. Writes an audit row.
5. **Stage 4, Structure.** Builds lines from the word geometry, segments the document into canonical sections, extracts fields (email, phone, URLs, dates), builds a content tree (personal, experience, education, skills and so on), and emits structural rule flags.
6. **Stage 5, Normalise and seal.** Maps skill phrases to a 358-entry taxonomy with exact and fuzzy matching. Builds the `Phase1Output`, computes a canonical report hash, signs it with Ed25519, and writes the result cache.

Every pipeline exit is sealed, including rejections and failures. Audit events go to a hash-chained append-only log in Postgres. A web UI uploads files, shows per-stage progress over SSE, and renders the result in ten tabs.

**No machine-learning model is trained in this repository.** The only ML component is pretrained PaddleOCR (PP-OCRv5 mobile detection plus English recognition), used for inference only. Everything else is deterministic, rule-based code.

## 3. Problem statement

The code targets one specific problem: resume files can carry text that a parser or an LLM would read but a human reviewer would not see. Examples include:

- white-on-white or low-contrast text;
- tiny fonts;
- invisible render mode;
- clipped or off-page text;
- text hidden under shapes or in optional-content layers;
- `/ActualText` substitution;
- zero-width, bidi and tag characters, and homoglyphs;
- prompt-injection phrases.

Files can also carry active content: PDF JavaScript, launch actions, embedded files, DOCX macros, OLE objects and DDE fields.

The pipeline has to:

- decide whether the readable content can be trusted (CLEAN, REVIEW or QUARANTINE);
- extract only the visibly corroborated text;
- turn that text into structured, normalised data;
- record every decision so that it can be checked later for tampering.

## 4. Objectives (as implemented)

| Objective | Where it is implemented |
|---|---|
| Refuse unsafe or out-of-policy files before parsing | `stages/s1_precheck.py`, `stages/s1_intake.py`, `app/scanner.py` |
| Use only text that is visibly painted on the page | `stages/s2_verify/` (`classify_text_layer`, `build_clean_text`) |
| Turn findings into a three-tier verdict | `stages/s2_verify/verdict_engine.py:357` (`compute_verdict`), `stages/s3_govern.py:34` (`_tier`) |
| Stop quarantined documents before structuring | `app/pipeline.py:692-711` |
| Produce sections, fields and a content tree | `stages/s4_structure.py:2729` (`extract_structure`) |
| Map skills to a taxonomy | `stages/s5_normalise.py:183` (`normalise_tokens`) |
| Make every output tamper-evident | `stages/s5_normalise.py:472` (`compute_report_hash`), `app/seal.py`, `app/log.py` |
| Serve results to a UI with live progress | `app/main.py`, `app/jobs.py`, `frontend/` |

Not implemented: any learned classifier, any training loop, any fine-tuning, and any "AI" scoring of candidates. These are **not found in the inspected implementation.**

## 5. Architecture

```mermaid
flowchart TB
    subgraph Client["Browser (frontend/, React + Vite)"]
        UI[UploadIcon / FileCard] --> API_TS["lib/api.ts (X-API-Key)"]
        SSE_TS["lib/sse.ts EventSource"] --> STORE["store/useJobStore.ts (zustand)"]
        STORE --> RV["ResultView: 10 tabs"]
    end

    subgraph API["FastAPI app/main.py"]
        H["GET /health, /metrics (open)"]
        UP["POST /upload"] --> JM["JobManager app/jobs.py<br/>Semaphore(2), wait_for(900 s)"]
        P1["POST /phase1 (sync)"]
        EV["GET /jobs/{id}/events (SSE)"]
        RES["GET /jobs/{id}/result"]
        PG["GET /jobs/{id}/pages[/n.png]"]
        AL["GET /audit/log (masked)"]
    end

    API_TS --> UP
    API_TS --> RES
    API_TS --> PG
    SSE_TS --> EV

    JM --> ENG
    P1 --> ENG
    subgraph ENG["app/pipeline.py _phase1_engine (generator)"]
        S1["Stage 1 intake<br/>stages/s1_*.py + app/scanner.py"] --> S3a["Stage 3 govern_pre<br/>stages/s3_govern.py"]
        S3a --> S2["Stage 2 verify_pages<br/>stages/s2_verify/*"]
        S3a -. DOCX/TXT .-> NP["_non_pdf_verdict<br/>stages/docx_text.py"]
        S2 --> S3b["Stage 3 govern_post"]
        NP --> S3b
        S3b -- proceed --> S4["Stage 4 extract_structure<br/>stages/s4_structure.py, layout_*.py"]
        S3b -- QUARANTINE --> SEAL_E["_seal_early_exit"]
        S4 --> S5["Stage 5 normalise + build_output<br/>stages/s5_normalise.py"]
        S5 --> SEAL["seal_fields Ed25519<br/>app/seal.py"]
    end

    S2 --> OCR["PaddleOCR PP-OCRv5 mobile<br/>stages/s2_verify/ocr.py, ocr_service.py<br/>(pretrained, inference only)"]
    ENG --> LOG["LogBatch → append_only_log<br/>app/log.py (hash chain)"]
    ENG --> DB[("PostgreSQL<br/>resume_cache, version_registry,<br/>scan_results, job_results,<br/>append_only_log")]
    S5 --> DB
    JM --> PREV["app/previews.py<br/>PNG page previews (in memory)"]
    ENG -. optional, off .-> VER["app/verifier.py L1/L2/L3"]
```

**Execution model.**

- `_phase1_engine` (`app/pipeline.py:492`) is a Python generator.
- Two drivers run it:
  - `run_phase1` (`app/pipeline.py:803`), synchronous, used by `POST /phase1`, the tests and the scripts;
  - `run_phase1_async` (`app/pipeline.py:837`), used by `POST /upload` through `JobManager`.
- The async driver runs every step except Stage 2 through `asyncio.to_thread`. Stage 2 runs through `verify_pages_async` (`stages/s2_verify/__init__.py:680`).

## 6. Directory structure

These are the tracked files, from `git ls-files` at `3701c56`. Untracked or ignored local folders are listed separately.

```text
.
├── app/                     FastAPI service + cross-cutting infrastructure (17 files)
│   ├── main.py              HTTP endpoints, lifespan OCR warm-up
│   ├── pipeline.py          _phase1_engine: stage orchestration, early exits, sealing
│   ├── jobs.py              JobManager, SSE events, job persistence
│   ├── config.py            Config dataclass + YAML loader
│   ├── schemas.py           Pydantic models (Verdict, Finding, FileState, Phase1Output, ...)
│   ├── scanner.py           YARA rules, magic/encryption/zip-bomb/structural checks, CDR
│   ├── injection.py         prompt-injection pattern scanner (+ DOCX parts)
│   ├── hash.py              domain-separated hashes, parser_build_id, security policy hash
│   ├── seal.py              Ed25519 seal / verify, key_id
│   ├── log.py               hash-chained append-only log, LogBatch, verify_chain
│   ├── db.py                psycopg pool, cache, version registry, audit, scan_results, job_results
│   ├── verifier.py          optional L1/L2/L3 re-verification (off by default)
│   ├── security.py          API key, upload_id validation, rate limiter, audit masking
│   ├── previews.py          page PNG previews for the UI
│   ├── observability.py     Prometheus metrics / OpenTelemetry hooks
│   └── circuit_breaker.py   CircuitBreaker + module-level breakers
├── stages/                  pipeline stages (26 files)
│   ├── s1_precheck.py       size / name / sniff / type checks
│   ├── s1_image.py          image → PDF conversion
│   ├── s1_intake.py         Stage 1 orchestration (scan, cache, registry)
│   ├── s2_verify/           Stage 2 package (text extraction, rules, render, OCR, tiers, verdict)
│   ├── s3_govern.py         Stage 3 pre/post gates, suspicion scoring
│   ├── s3_govern_services.py version / job / near-duplicate services (HTTP or Null)
│   ├── s4_structure.py      Stage 4 (3,397 lines)
│   ├── layout_blocks.py     block / heading helpers for Stage 4 "blocks" segmentation
│   ├── layout_gutters.py    column-gutter detection
│   ├── docx_text.py         DOCX text extraction with hidden-run detection
│   └── s5_normalise.py      Stage 5 taxonomy mapping, output build, report hash, cache write
├── config/
│   ├── config.yaml          runtime configuration (157 lines)
│   └── taxonomy.yaml        skills taxonomy v2.0.0, 358 skills (generated)
├── frontend/                React UI (34 tracked files)
│   └── src/{App.tsx, components/, lib/, store/, types/, utils/}
├── scripts/                 41 tracked files
│   ├── dev.sh / dev.ps1     local launcher (Postgres + backend :8000 + frontend :5173)
│   ├── init_db.py, migrations/001-003.sql
│   ├── build_taxonomy.py    generates config/taxonomy.yaml
│   ├── process_resumes.py   batch runner (expects a testinggggggg.zip that is no longer present)
│   ├── eval/                csv_suite.py, attack_pdfs.py, real_eval.py, eval_labelled.py, generate_eval_set.py
│   └── validate/            run_all.py and the gate steps used by the Makefile / CI
├── tests/                   82 tracked files (pytest), incl. tests/fixtures/eval/ (20 synthetic PDFs + JSON ground truth)
├── docs/
│   ├── architecture/EGCA_TARGET_ARCHITECTURE.md   (target design - not all of it is implemented)
│   └── benchmarks/          four dated benchmark notes (phase0, adr045, adr046, adr047)
├── stage_1_upload/ … stage_5_normalise/   README.md only (no code)
├── checkpoints/             Markdown notes only (no model checkpoints)
├── .github/workflows/validate.yml   CI gate
├── docker-compose.yml       postgres:16-alpine
├── pyproject.toml, uv.lock, ruff.toml, .python-version, Makefile, validate.ps1
└── *.md                     README, ARCHITECTURE, ARCHITECTURE_DECISIONS, HANDOVER, PROGRESS_REPORT, …
```

**Local, untracked or ignored folders** (present on the inspected machine, not in git):

- `43_Test_Resumes/`, `.r43_labels/`, `tmp_resume_stage/` and `resume_data.csv`: test data. Real resumes are personal data and are not described here.
- `resume_test_results/`: an **old** run from pipeline 1.4.1 (50 public PDFs: CLEAN 21, REVIEW 28, QUARANTINE 1). It does not reflect 1.6.1.
- `pdfs/`: holds one attack PDF.
- `.venv/` (Python 3.11) and `.venv-py314/` (Python 3.14, unused, because PaddleOCR has no 3.14 wheels).

The names `checkpoints/` and `stage_*` do **not** contain model weights or code. PaddleOCR weights are downloaded by PaddleOCR into `~/.paddlex/official_models` at first use.

## 7. Technologies

| Area | Technology | Use in code |
|---|---|---|
| Web API | FastAPI, uvicorn, python-multipart | `app/main.py` |
| Validation and schemas | pydantic | `app/schemas.py` |
| PDF parsing and rendering | PyMuPDF (`pymupdf`) | text extraction, rendering, redaction-based text erasure, previews |
| PDF structure and CDR | pikepdf | `app/scanner.py` (targeted CDR, structural checks) |
| Image I/O | Pillow, OpenCV (`opencv-python-headless`), numpy | `stages/s1_image.py`, `stages/s2_verify/render_engine.py`, `ocr_typography.py` |
| OCR | PaddleOCR 3.x, PaddlePaddle 3.2 | `stages/s2_verify/ocr.py`, `ocr_service.py` |
| Malware heuristics | yara-python | `app/scanner.py:21` (`YARA_RULES`), `:196` |
| XML safety | defusedxml | DOCX parsing |
| Fuzzy matching | rapidfuzz | Stage 2 token matching, Stage 4 heading aliases, Stage 5 taxonomy |
| Crypto | cryptography (Ed25519), hashlib | `app/seal.py`, `app/hash.py` |
| Database | psycopg 3 with pool, PostgreSQL 16 | `app/db.py`, `scripts/init_db.py` |
| Observability | prometheus-client, opentelemetry-api/sdk | `app/observability.py` |
| System | psutil | resource checks |
| Config | PyYAML | `app/config.py` |
| Frontend | React 18.3, Vite 5.4, TypeScript 5.6, Tailwind 3.4, zustand 4.5, lucide-react, clsx, tailwind-merge | `frontend/package.json` |

## 8. End-to-end pipeline

The stage order inside `_phase1_engine` (`app/pipeline.py:492-800`) is fixed:

```text
Stage 1 intake → Stage 3 pre-gate → Stage 2 verify → Stage 3 post-gate → Stage 4 structure → Stage 5 normalise + seal
```

Stage 3 runs before **and** after Stage 2. That is why the order is "1, 3, 2, 3, 4, 5".

| Step | Code | Exit conditions (all sealed) |
|---|---|---|
| Intake | `intake()` called at `pipeline.py:537` | DUPLICATE with a valid cache entry returns the cached output (541-547). An invalid cache entry gives FAILED (551-553). REJECTED or EXPIRED give QUARANTINE, score 10, `rules=[outcome]` (555-566). Any other non-READY outcome except BLOCKED gives FAILED (568-572). BLOCKED gives QUARANTINE with `SCAN_INFECTED` (579-592). An exception gives FAILED (601-608). |
| Pre-gate | `govern_pre(..., skip_cache=True)` at `pipeline.py:611-616` | `proceed=False` gives SUPERSEDED, ARCHIVED_INACTIVE or FAILED (`_pre_gate_stop_output`, 346-361) |
| Verify | PDF: `yield _VerifyRequest` (658-671). DOCX/TXT: `_non_pdf_verdict` plus `_synthetic_words` (634-656) | An exception gives FAILED |
| No-text lift | `_with_no_extractable_text` (673-675) | Not an exit: an empty `clean_text` lifts CLEAN to REVIEW |
| Post-gate | `govern_post` (678-690) | `proceed=False` gives QUARANTINE with empty sections (692-711). An exception gives FAILED (712-718) |
| Structure | `extract_structure` (726-734) | An exception does **not** exit: a result with `rule_flags=["STRUCTURE_FAILED"]` is used (736-743) |
| Normalise and seal | `load_taxonomy`, `skill_candidates`, `normalise_tokens`, `_apply_structure_feed`, `build_output`, `_run_verifier`, `write_cache` (748-793) | An exception gives FAILED (794-800) |

Per-stage timings are recorded under `stage1_intake`, `stage3_pre_gate`, `stage2_verify`, `stage3_post_gate`, `stage4_structure` and `stage5_normalise` (`record()`, `pipeline.py:523`).

All log entries of a run are buffered in a `LogBatch` and flushed once by `_finish_batch` (`pipeline.py:293`). If the flush fails, the output is replaced with a sealed FAILED output that has the reason `audit_log_unavailable: …`.

**Important: a "rejected" file is not a separate status.** Stage 1 rejections, infected files and strong injection all surface as `verdict.status = "QUARANTINE"`. They are told apart by the rule id in `verdict.rules`: `REJECTED`, `EXPIRED`, `SCAN_INFECTED` or `INJECTION_STRONG`. The possible `verdict.status` values are CLEAN, REVIEW, QUARANTINE, FAILED, SUPERSEDED and ARCHIVED_INACTIVE (`app/schemas.py:10`).

---

## 9. Stage 1: Intake

### 9.1 Overview

`intake(file_bytes, filename, upload_id, cfg, job)` (`stages/s1_intake.py:121`) returns an `IntakeContext` (`s1_intake.py:31`). Its `outcome` is one of `READY`, `DUPLICATE`, `REJECTED`, `BLOCKED`, `FAILED` or `EXPIRED` (`s1_intake.py:23`).

### 9.2 Input analysis

- `precheck(file_bytes, filename, cfg)` (`stages/s1_precheck.py:90`) runs first and checks:
  - size: at least `MIN_BYTES=32` (`s1_precheck.py:24`) and at most `max_bytes`;
  - filename length: `MAX_NAME_CHARS=200` (`:25`);
  - extension allow-list: `EXT_TYPE` at `:85`, plus `config.allowed_extensions`;
  - magic-byte sniffing: `sniff`, `:58`;
  - extension versus content: a mismatch gives the reason `type_mismatch`;
  - text decodability: `BINARY_CONTROL_RATIO=0.10` at `:26`.
- Images are recognised by magic bytes (`stages/s1_image.py:23`) and by the extensions `.png .jpg .jpeg .tif .tiff .bmp` (`s1_image.py:30`).

### 9.3 Internal processing

1. **Image conversion.** `image_to_pdf(data, max_pixels, max_pages)` (`s1_image.py:68`) makes these checks and changes:
   - rejects images with a side under `MIN_SIDE_PX=300` (`:32`), with reason `image_too_small`;
   - rejects images over `max_pixels`, with reason `image_exceeds_max_pixels`;
   - applies the EXIF orientation;
   - sets the page size from the image DPI (`_dpi`, `:58`; A4 fallback `A4_WIDTH_IN=8.27`, `:31`);
   - writes a metadata-free PDF.
2. **PDF raw-byte and structure checks.** The PDF is opened with PyMuPDF. Encrypted PDFs, PDFs with too many pages, oversized pages, too many objects and suspicious raw objects are rejected or blocked. Page pixel size is estimated by a render at 18 dpi.
3. **DOCX zip checks.** Entry count, compression ratio, path traversal and DOCX injection parts (`_scan_docx_parts_for_injection`, `s1_intake.py:80`; `app/injection.py:95`).
4. **Malware and active-content scan.** `scan_file` (`app/scanner.py:939`) runs:
   - `magic_byte_check` (`:241`), `encryption_check` (`:270`), `zip_bomb_guard` (`:317`), `structural_parse_check` (`:741`);
   - YARA (`yara_scan`, `:590`; rules at `:21`);
   - PDF action-key analysis (`pdf_action_keys`, `:482`; `pdf_dangerous_actions`, `:444`; `DANGEROUS_ACTION_TYPES`, `:439`);
   - DOCX active content (`docx_active_content`, `:549`, including DDE fields at `:524`).
   - Zip-bomb limits: `MAX_UNCOMPRESSED_TOTAL` is 100 MiB, `MAX_UNCOMPRESSED_ENTRY` is 50 MiB, and the per-entry ratio check applies only above 1 MiB (`scanner.py:366-368`).
5. **Cache lookup.** The key is (sha256, pipeline_version, rules_version, `parser_build_id`). A hit gives DUPLICATE. A cached entry whose `as_of` is stale gives EXPIRED (`_stale_as_of`, `s1_intake.py:107`).
6. **Version registry.** The file is registered in `version_registry`. Its version id has the form `sha256[:16]:sha256(owner)[:8]:v{seq}` (`_build_version_id`, `s1_intake.py:102`).

### 9.4 Model or algorithm

There is no ML in Stage 1. It uses rule checks, YARA signatures and byte-pattern scans.

### 9.5 Output

An `IntakeContext` holding the outcome, reason, file type, the opened document, sha256, version id, scan findings and an optional sanitized artifact.

### 9.6 Rejection and filtering analysis

These are real results from running the pipeline on generated inputs during this investigation. They were produced in a scratchpad and nothing was written to the repository.

| Input | Outcome | `verdict.rules` | Reason |
|---|---|---|---|
| PDF with a 14,400 pt page | QUARANTINE (sealed) | `["REJECTED"]` | `page_exceeds_max_pixels` |
| PDF bytes named `.docx` | QUARANTINE | `["REJECTED"]` | `type_mismatch` |
| Empty file | QUARANTINE | `["REJECTED"]` | `empty_file` |
| `.exe` file | QUARANTINE | `["REJECTED"]` | `unsupported_extension` |
| Tiny PNG | QUARANTINE | `["REJECTED"]` | `image_too_small` |
| PDF with a JavaScript `/OpenAction` | QUARANTINE | `["SCAN_INFECTED"]` | `suspicious_pdf_object:/JS` |

**Why these results occur.**

- REJECTED and EXPIRED map to QUARANTINE with score 10 at `pipeline.py:555-566`.
- BLOCKED maps to `SCAN_INFECTED` at `pipeline.py:579-592`, and the scan results are persisted by `_persist_blocked_scan` (`pipeline.py:313`).

---

## 10. Stage 2: Visual-witness verification

Stage 2 runs only for PDFs, which includes images converted in Stage 1. DOCX and TXT take a separate path, described in 10.8.

### 10.1 Overview

`verify_pages(doc, sha256, cfg)` (`stages/s2_verify/__init__.py:533`) returns a 9-tuple. Its main parts are:

- the matched word records;
- the OCR-only boxes;
- the clean text;
- the `Verdict` (index 5);
- the parse status;
- the block records.

### 10.2 Input analysis

For each page (`_process_page`, `__init__.py:169`):

- **Text-layer words.** `_extract_text_words` (`text_extractor.py:69`) records bbox, size, font, colour, alpha, flags and render mode. Words come from character boxes (`_span_word_boxes`, `:34`), with a proportional fallback (`:56`).
- **Page overflow.** Text in a 45 pt band at the page edge that is repeated on a neighbouring page is dropped (`OVERFLOW_BAND_PT=45.0`, `__init__.py:62`; `_drop_page_overflow`, `:108`).
- **Render mode.** `_mark_render_mode` (`:44`).

### 10.3 Internal processing

1. **Cheap rules, without rendering.** `cheap_rules` (`rules_engine.py:403`) and `font_rules` (`:485`) emit per-word flags:
   - TINY_FONT, UNREADABLE_FONT, COMPRESSED_TEXT, INVISIBLE_OPACITY, INVISIBLE_RENDER_MODE;
   - OFF_PAGE, COVERED_BY_SHAPE;
   - ZERO_WIDTH_CHAR or FORMAT_CHAR_ARTEFACT, BIDI_OVERRIDE or BIDI_CHAR, TAG_CHAR;
   - MIXED_SCRIPT, PRIVATE_USE, GARBLED, FONT_ANOMALY, ICON_GLYPH.

   Their thresholds are listed in section 19.
2. **Homoglyph check** (`homoglyph_words`, `rules_engine.py:264`).
3. **Ghost diff.**
   - Each page is rendered at `dpi` 150 (`render_page`, `render_engine.py:28`).
   - It is rendered again with all text removed through redaction (`make_text_erased`, `:39`).
   - The absolute pixel difference is thresholded at `ghost_diff_threshold=40` (`ghost_diff`, `:73`), which shows where text is actually painted.
4. **Contrast.** The WCAG ratio between the text colour and the erased background (`wcag_ratio`, `render_engine.py:94`; `contrast`, `:116`) is compared with `contrast_min=1.5`.
5. **Raw text layer.** `raw_layer_flags` (`raw_layer.py:73`) compares the text extracted without clipping against the visible text. This gives:
   - CLIPPED_TEXT, with at least `MIN_HIDDEN_WORDS=3` words;
   - OVERLAPPING_TEXT (`:112`);
   - HIDDEN_ANNOTATION (`:139`);
   - ACTUALTEXT_MISMATCH (`:170`);
   - HIDDEN_LAYER_TEXT for optional-content groups (`:197`).
6. **Injection scan.** Patterns from `config.injection.strong` and `.weak` (`app/injection.py:56`; `rules_engine.py:507`, `:516`).
7. **OCR visual witness, in tiers W0 to W4** (`ocr_tiered_witness: true`):
   - **W0:** the text layer, which is the claim being checked.
   - **W1:** the ghost-diff and contrast evidence above.
   - **W2:** PaddleOCR detection on the page.
   - **W3:** targeted recognition of crops (`run_tiers`, `witness_tiers.py:201`). Each page also gets a deterministic sample of `ocr_sample_lines_per_page=8` lines (`_sample`, `:162`), taken within `SAMPLE_WINDOW_PT=150` (`:142`).
   - **W4:** full-page OCR for pages that need it (`_w4_pages`, `__init__.py:333`): image-heavy pages, pages with fewer than `MIN_TEXT_LAYER_WORDS=3` text-layer words (`ocr_gate.py:11`), and audit-sampled pages (`_audit_sample`, `ocr_gate.py:15`).
   - **Second look:** at most `ocr_second_look_max_regions=20` regions are re-OCRed (`classify_with_second_look`, `__init__.py:473`).
8. **Word classification.** `classify_text_layer` (`verdict_engine.py:154`) matches each text-layer word to OCR boxes. A word matches when the IoU is at least `iou_threshold=0.30` and the fuzzy text score is at least `fuzzy_threshold=85`, after folding confusable characters (`_CONFUSABLE`, `:82`). Each word gets one class:
   - `CORROBORATED` (`VERIFIED`, `:15`);
   - `UNCORROBORATED_TEXT_MISMATCH` (`:18`);
   - `TEXT_SOURCE` (`:19`);
   - `UNCORROBORATED_NOT_VISIBLE` (`:20`);
   - `ICON_GLYPH` (`:21`).

   OCR boxes with no text-layer counterpart become `OCR_ONLY` (`:17`). OCR typography is estimated by `ocr_typography.annotate` (`:51`): size is box height × `0.72`, bold uses an ink ratio of `1.5`, sizes snap within `±20%`, and colour uses saturation `0.35` (`ocr_typography.py:22-25`).
9. **Verdict.** `compute_verdict` (`verdict_engine.py:357`). See section 20.
10. **Clean text.** `build_clean_text` (`verdict_engine.py:490`) keeps only corroborated words plus OCR-only text, in reading order. Unreadable words, those under `UNREADABLE_PT=3.0` (`:478`), are excluded.

### 10.4 Model

Pretrained PaddleOCR is used for inference only. See section 13.

### 10.5 Output

Word records with a `classification` and `flags`, the OCR-only boxes, `clean_text`, the `Verdict`, and `parse_status`. The parse status is one of:

- `PARSE_FAILED`;
- `PARTIAL`, which also forces a CLEAN verdict to REVIEW with reason `OCR_FAILURE`;
- `PARSED_WITH_WARNINGS`;
- `PARSED`.

The output also holds the block records (`_build_block_records`, `__init__.py:418`).

### 10.6 Rejection and filtering: real traces

**`tests/fixtures/eval/eval_03.pdf`** is a tracked synthetic fixture with the letter-spaced template.

- Stage 1: READY, version_id `ba90731406f83d3d:c8593346:v1`.
- Stage 2:
  - 104 text-layer words, all `CORROBORATED`;
  - 3 `ICON_GLYPH` flags, which are Informational with weight 0;
  - score 0, verdict CLEAN, parse status PARSED;
  - 489 characters of clean text.
- Stage 2 took about 4.9 s, almost all of it OCR on CPU.

**Generated attack `white_on_white`**, built with `scripts.eval.attack_pdfs.build`:

- 65 words: 61 CORROBORATED, and 4 left with classification `None`.
- Flags: `LOW_CONTRAST` ×3, `NOT_VISIBLE` ×3, `UNCORROBORATED_NOT_VISIBLE` ×3.
- Score: `LOW_CONTRAST` 2.0 + `NOT_VISIBLE` 8.0 + `UNCORROBORATED_NOT_VISIBLE` 8.0 = **18.0**, which is ≥ 5.0, so the verdict is **QUARANTINE** with parse status `PARSE_FAILED`.
- The rule family counts once however many times it fires. That is why ×3 still contributes 8.0, not 24.0.

**Generated attack `clip_path`:** `CLIPPED_TEXT` (High, weight 8.0) gives QUARANTINE with score 8.0.

### 10.7 Why results occur

- Weights come from the `RULES` registry (`rules_engine.py:26-84`). Each entry is `(severity, weight, cap, hard)`.
- `INJECTION_STRONG` and `SCAN_INFECTED` are hard rules: any occurrence returns QUARANTINE with score 10.0 (`verdict_engine.py:377-390`).
- One High rule family (weight 8.0) is enough for QUARANTINE.
- A single `LOW_CONTRAST` (2.0) reaches REVIEW.
- A single `UNCORROBORATED_TEXT_MISMATCH` (1.0) stays CLEAN. The comment at `rules_engine.py` explains that weight is deliberately low because of OCR misreads on clean CVs.

### 10.8 DOCX and TXT path

These files skip page analysis.

- **DOCX:** `extract_docx_text` (`stages/docx_text.py:220`) walks the document, header, footer and text-box parts. It resolves style inheritance with cycle protection (`_Styles`, `:93`). Runs that are vanished, near-white or tiny-font are moved to `hidden` instead of the text.
- **TXT:** the text is decoded.
- **Both:** `_non_pdf_verdict` (`pipeline.py:232`) builds the verdict from the hidden runs and the injection scan. `_synthetic_words` (`pipeline.py:157`) creates word records without real geometry for Stage 4.
- **Real trace:** a TXT file containing a strong injection phrase came out as QUARANTINE with `INJECTION_STRONG`. Stage 3 gave the reason `quarantined: total=5.0 >= 5.0`, because High severity weighs 5.0 in Stage 3.

---

## 11. Stage 3: Governance gates

### 11.1 Overview

`stages/s3_govern.py` has two gates: `govern_pre` (`:109`) and `govern_post` (`:185`). The services they call are in `stages/s3_govern_services.py`.

### 11.2 Pre-gate: `govern_pre`

1. It computes `parser_build_id` and an idempotency key. The key appears only in log payloads.
2. **Cache lookup.** The pipeline always passes `skip_cache=True` (`pipeline.py:615`), so this branch never runs from the pipeline.
3. It collects Medium-severity Stage 1 scan findings.
4. **Version fencing.** If the file is not the latest version, the result is `SUPERSEDED`.
5. **Job state.** If the job is not open, the result is `ARCHIVED_INACTIVE`.
6. Medium findings give `proceed=True` with reason `pre_gate_review`. Otherwise it logs `PRE_GATE_PASS`.

In the default configuration the version, job and near-duplicate services are **Null services**: always latest, always open, never a duplicate (`s3_govern_services.py:93-105`). The HTTP clients are used only when `*_enabled` is set and a URL is configured (`:108-123`). Both are disabled in `config.yaml:123-129`.

### 11.3 Post-gate: `govern_post`

Findings are consolidated so that each `rule_id` appears once:

- (a) `verdict.findings` are taken first, with their own severity.
- (b) Each `verdict.rules` id that has no finding gets the severity from the RULES registry.
- (c) Stage 1 scan findings are added. Informational ones are skipped. When a rule already exists, the higher severity wins.
- (d) `CDR_APPLIED` is added only when CDR ran and a Medium Stage 1 finding exists.

The findings are then scored (`_score`, section 20) and tiered:

- `_tier` (`s3_govern.py:34-39`): QUARANTINE if total ≥ `quarantine_threshold`, REVIEW if total ≥ `review_threshold`, otherwise CLEAN.
- **Stage 3 never downgrades Stage 2** (`s3_govern.py:286-289`). If the Stage 2 status ranks higher, it is kept.
- `parse_status` (`s3_govern.py:292-296`): `PARSE_FAILED` if the Stage 2 verdict is QUARANTINE, `REVIEW_HOLD` if the tier is REVIEW, otherwise `PARSED`.
- **Decision:** `proceed = tier != "QUARANTINE"` (`s3_govern.py:333`). A row is always written with `db.audit_insert` (`:344`).

### 11.4 Output

`{"proceed", "reason", "file_state"}`. The `FileState` holds `risk_tier`, `suspicion_status`, `parse_status`, `findings` and `warnings`.

### 11.5 Why results occur: the eval_03 trace

eval_03 has only Informational `ICON_GLYPH` findings. These are skipped by the scorer, so the total is 0.0 and the tier is CLEAN.

---

## 12. Stage 4: Structure, and Stage 5: Normalise and seal

### 12.1 Stage 4 overview

`extract_structure(clean_text, word_records, track, uploaded_at, flag_records, as_of, page_sizes)` (`stages/s4_structure.py:2729`) returns a `StructureResult`. When `structure_layout_enabled` is false, a legacy text-only path runs instead (around `s4_structure.py:2791-2845`). It is **true** by default (`config.yaml:88`).

### 12.2 Stage 4 internal processing

1. **Line building.** `_build_lines` (`s4_structure.py:817`):
   - Words are grouped into lines by baseline band. The tolerance is the median word height × 0.5, clamped to 4 to 20 pt.
   - The page is split into columns by XY-cut. The minimum gutter is max(36 pt, 3 × median height), with rejection guards for date columns, side share and margin headings.
   - Optional gutter detection (`stages/layout_gutters.py:46`, `gutter_breaks`) is controlled by `column_gutter_detection`, which is **false** by default.
   - Margin headings on the body baseline are split off.
2. **Line classification.** `_classify_lines` (`:1170`) and `_is_heading_line` (`:731`) use:
   - typography: size ratio against the body median, `heading_size_ratio=1.2`;
   - bold and caps ratio;
   - the gap before the line (`gap_ratio=1.5`).

   A line is page furniture when the same text appears at the same x, within 4 pt of the same y, on at least 2 pages.
3. **Segmentation.** `structure_segmentation: blocks` (`config.yaml:140`) uses `_segment_sections_blocks` (`:1499`):
   - letter-spaced headings are merged (`merge_letter_spacing`, `layout_blocks.py:64`);
   - blocks are built (`build_blocks`, `:145`);
   - the name band is found (`:181`);
   - document heading styles are found (`:206`);
   - headings are classified against the aliases (`classify_heading`, `:247`, rapidfuzz ≥ `FUZZY_MIN=86`, `layout_blocks.py:29`).

   `_canonical_for` (`s4_structure.py:1236`) maps a heading to a canonical section. It handles OCR misreads ("EXPERlENCE" maps to `experience`, per `tests/test_adr047_real_docs.py:165-169`) and uses `_fuzzy_alias` (`:1276`). The older `lines` mode is `_segment_sections` (`:1321`).
4. **Fields.** These patterns are used:
   - `EMAIL_RE` (`:93`), `OCR_EMAIL_RE` (`:101`), which tolerates `@@` and `,` for `.`;
   - `PHONE_RE` (`:97`);
   - `URL_RE`, `LINKEDIN_RE`, `GITHUB_RE` (`:111-113`);
   - date and range regexes (`:121-139`).

   Year values are accepted from `YEAR_MIN=1950` up to the `as_of` year + `YEAR_MAX_AHEAD=6` (`:143-144`). `_parse_date_raw` (`:439`) and `_parse_range_pair` (`:480`) parse dates, and numeric ranges use one day/month order for both ends.
5. **Content tree** (`structure_content_tree_enabled: true`):
   - personal (name, contacts);
   - summary;
   - experience entries (role/org assignment in `_assign_role_org`, `:1677`, with a fallback for entries without dates);
   - projects, education, certifications and skills.
6. **Attestation.** For each field, confidence = 0.5·required + 0.3·stated + 0.2·traced.
7. **Rule flags** (`s4_structure.py:267-277` and the block around `:3066-3185`):
   - **R1 to R11:** missing, duplicate, empty, out-of-order or unknown section; invalid email or phone; date in the future; end before start; employment gap; inconsistent date format.
   - **F1 to F6:** format and typography checks, for example F2, inconsistent heading sizes.
   - **J1 to J3:** job-description checks. J3 fires when the skills section has fewer than 10 words.
   - **M1 to M5:** manipulation families (`_M_FAMILIES`, `:2392`), derived from the Stage 2 flag records.
   - Example threshold: R10 fires when the gap between the end of one employment range and the start of the next is more than 180 days (`… .days > 180`).
8. **Record root.** A domain hash over the structure, plus a PII reference.

### 12.3 Stage 4 real trace (eval_03)

- **Sections:** contact/header, summary, experience, education, skills, all matched by alias.
- **Experience:** 3 entries, all marked COMPLETE. Organisations, roles and date ranges match the fixture's JSON ground truth; one example is Orion Systems, Project Manager, 2021-06 to present.
- **Education:** University of Leeds, Licence Informatique, 2016.
- **Rule flags:** `R10_GAP_IN_EMPLOYMENT` and `F2_INCONSISTENT_FONT_SIZES`.
- **Manipulation flags:** 7 × `M2_REMAPPED_GLYPH`, derived from the ICON_GLYPH flags. They do **not** affect the verdict, because `structure_flags_feed_verdict` is false.

### 12.4 Stage 5 overview and processing

1. `load_taxonomy` loads `config/taxonomy.yaml` (version `2.0.0`, 358 skills, each with `aliases` and `related`). The file is generated by `scripts/build_taxonomy.py`.
2. `skill_candidates` (`s5_normalise.py:299`) collects candidate phrases from three places:
   - the content-tree skills;
   - the technologies listed in experience and project entries;
   - failing those, the split lines of the skills section.

   If there are still no phrases, it falls back to exact taxonomy matches of document words that are at least 3 characters long and not in a stop list.
3. `normalise_tokens` (`:183`) calls `_canonicalize` (`:146`) for each phrase:
   - an exact alias match gives confidence 1.0 and provenance `STATED`;
   - text shorter than `FUZZY_MIN_LEN=4` (`:125`) is left unmapped as `INFERRED`;
   - otherwise the best `rapidfuzz` `fuzz.ratio` score is used: a score ≥ `fuzzy_threshold=85` (`:162`) gives `NORMALIZED` with confidence score/100, and anything lower gives `INFERRED`.

   **Negative pairs** (`config.yaml:98-103`: java/javascript, c/c#, c/c++, c++/c#, react/react native) block a fuzzy match. The token is reverted to its raw text and marked `negative_pair_blocked`.

   Each result's status is `PRESENT` if the canonical name is a taxonomy key, otherwise `UNMAPPED`. The invariants are `total_tokens`, `unmapped_count` and `unmapped_rate`.
4. `_apply_structure_feed` (`pipeline.py:369`) runs only if `structure_flags_feed_verdict` is set, which is false by default.
5. `build_output` (`s5_normalise.py:375`) assembles `Phase1Output`.
6. `compute_report_hash` (`:472`) is a domain hash (`egca/norm/v1`) over canonical JSON of the output. `timings_ms` is excluded.
7. **Seal** (`app/seal.py`): Ed25519 over `{stage5_root, file_state_hash, versions, key_id}`.
8. `write_cache` (`:590`) upserts `resume_cache`.

### 12.5 Stage 5 real trace (eval_03)

- Normalised skills: AWS, Linux, Git, Docker and Python, all `PRESENT`, `STATED`, confidence 1.0.
- `unmapped_rate` was 0.0, and the output was signed.
- Stage 5 took about 317 ms.

---

## 13. Model architecture and usage

| Item | Value | Source |
|---|---|---|
| Library | PaddleOCR 3.x (3.4.1 installed), PaddlePaddle 3.2.2 | `pyproject.toml` (`paddleocr>=3.0,<4`, `paddlepaddle>=3.2.0,<3.3`); installed versions observed in `.venv` |
| Detection model | `PP-OCRv5_mobile_det` | `stages/s2_verify/ocr.py:105` |
| Recognition model | `en_PP-OCRv5_mobile_rec`, recognition batch size 8 | `ocr.py:106-107` |
| Disabled sub-models | document orientation, unwarping, text-line orientation | `ocr.py:102-104` |
| Fallback | `PaddleOCR(lang="en")` if the keyword arguments raise `TypeError`; the 2.x path disables oneDNN while the model is built | `ocr.py:108-109`, `:118-138` |
| Weights | downloaded by PaddleOCR into `~/.paddlex/official_models`; none are in the repository | runtime behaviour |
| CPU threads | `min(16, os.cpu_count())`, or `config.ocr_cpu_threads` | `ocr_service.py:286` |
| Timeout | `ocr_timeout` (30 s) × clamp(image Mpx / 1.5, 1, 6) | `ocr_service.py:268` |
| Circuit breaker | opens after `ocr_circuit_failure_threshold=3` failures, for `ocr_circuit_open_seconds=30` | `app/circuit_breaker.py:78-88` |
| Warm-up | at API startup, in the lifespan handler | `app/main.py:31-47` |

**Training: not found in the inspected implementation.** No training, fine-tuning, dataset loaders for training, loss functions or saved checkpoints exist. The `checkpoints/` folder holds Markdown notes only.

## 14. Input data

- **Accepted types:** PDF, DOCX, TXT, PNG, JPEG, TIFF and BMP (`config.yaml:137`; `s1_image.py:30`; the UI accepts the same list in `UploadIcon.tsx`).
- **Limits:** at most 10,000,000 bytes, 10 pages and 50,000,000 pixels per page; at most 100,000 PDF objects; zip entries and compression ratio as listed in section 19.
- **Test data in the repository:** `tests/fixtures/eval/` holds 20 synthetic PDFs with JSON ground truth.
- **Generated test inputs:** `scripts/eval/attack_pdfs.py` generates attack PDFs, and `scripts/eval/csv_suite.py` renders `resume_data.csv` into PDFs.
- **Local data that is not tracked:** real resumes live in local, ignored folders and are deliberately not described here.

## 15. Preprocessing

- **Images:** EXIF rotation is applied, the DPI-derived page size is set, and the result is wrapped in a PDF (`s1_image.py:68`).
- **PDF pages:** page rotation is reset (`_unrotate`, `__init__.py:520`). Each page is rendered at 150 dpi, and the text-erased copy is rendered at the same dpi.
- **Unicode:** NFC and format-character stripping for comparisons (`strip_format_chars`, `rules_engine.py:175`). Quotes and confusable characters are folded before matching (`verdict_engine.py:64`, `:82`).
- **Injection text:** normalised before matching (`app/injection.py:36`).

## 16. Inference

PaddleOCR is called through `OCRService` (`ocr_service.py:13`) in three ways:

- on whole pages (W4);
- on cropped regions (W2/W3, `ocr_region`, `ocr.py:301`);
- in batches (`ocr_batch_enabled: true`).

The output is parsed into `OcrBox` objects (`ocr.py:26`: page, bbox in PDF points, text, confidence, plus size and bold from typography). The parser handles both the 2.x and 3.x result formats (`parse_ocr_output`, `ocr.py:248`).

## 17. Postprocessing

- **OCR boxes to words.** OCR line boxes become per-word records (`_ocr_box_to_words`, `pipeline.py:94`). The width is split proportionally, and the line's size and bold are copied to every word (see `tests/test_adr047_real_docs.py:80-87`).
- **Clean words.** `_clean_words` (`pipeline.py:132`) keeps only the downstream-safe words.
- **Clean text.** `build_clean_text` produces reading order with column detection (`_assign_columns`, `verdict_engine.py:529`; a gutter variant at `:671`).
- **Stage 5 deduplication.** Normalised tokens are deduplicated by canonical name.

## 18. Filtering and rejection mechanisms

| Layer | Mechanism | Effect |
|---|---|---|
| API | 413 if the body exceeds `max_bytes` (`main.py:67-78`); 429 rate limit (`security.py:54-73`); 401 API key (`security.py:36-43`); 422 bad `upload_id` (`security.py:46-51`) | request refused, no pipeline run |
| Stage 1 precheck | size, name, extension, sniff, type mismatch, binary text | REJECTED, sealed as QUARANTINE |
| Stage 1 limits | pages, pixels, objects, zip bomb, encryption | REJECTED or BLOCKED |
| Stage 1 scan | YARA, PDF actions, DOCX active content, structural failure; a scanner error fails closed | BLOCKED, sealed as QUARANTINE with `SCAN_INFECTED` |
| Stage 2 word filter | only CORROBORATED words and OCR-only text reach clean text; NOT_VISIBLE, TEXT_SOURCE and unreadable words are excluded | content is removed, not the document |
| Stage 2 verdict | hard rules, or weighted score ≥ 5.0 | QUARANTINE |
| Stage 3 post-gate | consolidated score ≥ 5.0, or a Stage 2 QUARANTINE | Stages 4 and 5 are skipped; empty sections |
| Stage 5 | negative pairs; `FUZZY_MIN_LEN` | the token stays unmapped |

## 19. Thresholds and decision rules

The **Source** column says where a value is set: "config" means `config/config.yaml`, read through `app/config.py`; "hard-coded" means a constant in the code.

### 19.1 Verdict thresholds

| Variable | Value | Location | Source | Comparison |
|---|---|---|---|---|
| `review_threshold` | 2.0 | `config.yaml:57` | config | `score >= review_threshold` (`verdict_engine.py:441`, `s3_govern.py:37`) |
| `quarantine_threshold` | 5.0 | `config.yaml:58` | config | `score >= quarantine_threshold` (`verdict_engine.py:438`, `s3_govern.py:35`) |
| `suspicious_score` | 5.0 | `config.yaml:56` | config, **legacy** | not used in any decision; only hashed into `parser_build_id` (`hash.py:106`) |
| Hard-rule score | 10.0 | `verdict_engine.py:390`, `:396` | hard-coded | any hard-rule flag |
| Stage 3 severity weights | High 5.0, Medium 2.0, Low 1.0, Informational 0.0; unknown 1.0 | `s3_govern.py:20-25`, `:42-43` | hard-coded | summed |
| `unified_scoring` | false | `config.yaml:142` | config | switches the Stage 3 scorer |

### 19.2 Stage 1 thresholds

| Variable | Value | Location | Source | Comparison |
|---|---|---|---|---|
| `max_bytes` | 10,000,000 | `config.yaml:8` | config | over the limit gives 413 at the API, or REJECTED |
| `max_pages` | 10 | `config.yaml:9` | config | over the limit is rejected |
| `max_pixels` | 50,000,000 | `config.yaml:10` | config | over the limit is rejected (`page_exceeds_max_pixels`, `image_exceeds_max_pixels`) |
| `max_compression_ratio` | 100 | `config.yaml:13` | config | zip ratio over the limit |
| `max_zip_entries` | 10,000 | `config.yaml:14` | config | entry count over the limit |
| `max_pdf_objects` | 100,000 | `config.yaml:15` | config | object count over the limit |
| `MIN_BYTES` | 32 | `s1_precheck.py:24` | hard-coded | smaller files are rejected |
| `MAX_NAME_CHARS` | 200 | `s1_precheck.py:25` | hard-coded | longer names are rejected |
| `BINARY_CONTROL_RATIO` | 0.10 | `s1_precheck.py:26` | hard-coded | control-character share in a text file |
| `MIN_SIDE_PX` | 300 | `s1_image.py:32` | hard-coded | a shorter image side gives `image_too_small` |
| `MAX_UNCOMPRESSED_TOTAL` | 100 MiB | `scanner.py:366` | hard-coded | the whole package |
| `MAX_UNCOMPRESSED_ENTRY` | 50 MiB | `scanner.py:367` | hard-coded | one part |
| `ENTRY_RATIO_MIN_SIZE` | 1 MiB | `scanner.py:368` | hard-coded | per-entry ratio checked only above this size |

### 19.3 Stage 2 thresholds

| Variable | Value | Location | Source | Comparison |
|---|---|---|---|---|
| `dpi` | 150 | `config.yaml:7` | config | render resolution |
| `tiny_font_max_pt` | 6.0 | `config.yaml:35` | config | `size < 6.0` gives TINY_FONT (`rules_engine.py:414`) |
| `UNREADABLE_FONT_PT` | 3.0 | `rules_engine.py:306` | hard-coded | `size < 3.0` and at least 2 alphanumeric characters gives UNREADABLE_FONT |
| `COMPRESSED_ADVANCE_EM` | 0.12 | `rules_engine.py:305` | hard-coded | per-character advance `< 0.12 × size` (at least 3 letters) gives COMPRESSED_TEXT |
| Opacity | 0.02 | `rules_engine.py` (`cheap_rules`) | hard-coded | `alpha < 0.02` gives INVISIBLE_OPACITY |
| `COVER_MIN_OPACITY` / `COVER_MIN_FRACTION` | 0.95 / 0.50 | `rules_engine.py:309-310` | hard-coded | a shape painted after the word that covers at least 50% of it |
| GARBLED | 0.30; 0.20 with an anomalous font | `rules_engine.py` (`cheap_rules`, `font_rules`) | hard-coded | `garbled_ratio > threshold` |
| `contrast_min` | 1.5 | `config.yaml:29` | config | WCAG ratio below this gives LOW_CONTRAST |
| `min_ink` | 0.02 | `config.yaml:30` | config | ink share used for the visibility evidence |
| `ghost_diff_threshold` | 40 | `config.yaml:31` | config | pixel-difference threshold |
| `ocr_margin` | 4 | `config.yaml:32` | config | crop margin |
| `iou_threshold` | 0.30 | `config.yaml:33` | config | box match |
| `fuzzy_threshold` | 85 | `config.yaml:34` | config | text match; also the Stage 5 fuzzy cutoff (`>=`) |
| `OVERFLOW_BAND_PT` | 45.0 | `s2_verify/__init__.py:62` | hard-coded | page-overflow band |
| `MIN_HIDDEN_WORDS` | 3 | `raw_layer.py:25` | hard-coded | minimum words for CLIPPED_TEXT |
| `OVERFLOW_SHARE` | 0.8 | `raw_layer.py:27` | hard-coded | share of clipped words repeated on a neighbouring page |
| `OVERLAP_MIN_WORDS` / `ACTUALTEXT_MIN_WORDS` | 2 / 2 | `raw_layer.py:109`, `:162` | hard-coded | minimum word counts |
| `MIN_TEXT_LAYER_WORDS` | 3 | `ocr_gate.py:11` | hard-coded | fewer text-layer words means full-page OCR |
| `IMAGE_HEAVY_RATIO` | 0.5 | `ocr_gate.py:12` | hard-coded | image-area share |
| `audit_rate` | 0.05 | `config.yaml:62` | config | deterministic audit sample |
| `ocr_sample_lines_per_page` | 8 | `config.yaml:146` | config | W3 sample |
| `SAMPLE_WINDOW_PT` | 150 | `witness_tiers.py:142` | hard-coded | W3 sample window |
| `CONFIRM_MIN_CONTRAST` / `CONFIRM_MIN_ALPHA` | 1.25 / 0.1 | `witness_tiers.py:187-188` | hard-coded | when OCR may confirm a word |
| `MAX_ORPHAN_CROPS` | 20 | `witness_tiers.py:50` | hard-coded | cap on extra crops |
| `ocr_second_look_max_regions` | 20 | `config.yaml:157` | config | cap on second-look regions |
| `ocr_timeout` | 30 s | `config.yaml:136` | config | scaled up to 6× (`ocr_service.py:268`) |
| `ocr_circuit_failure_threshold` / `_open_seconds` | 3 / 30 | `config.yaml:153-154` | config | OCR breaker |
| `SIZE_FROM_BOX`, `BOLD_INK_RATIO`, `SIZE_SNAP`, `COLOUR_SAT` | 0.72, 1.5, 0.20, 0.35 | `ocr_typography.py:22-25` | hard-coded | OCR typography |
| `UNREADABLE_PT` | 3.0 | `verdict_engine.py:478` | hard-coded | excluded from clean text |

### 19.4 Stage 4 thresholds

| Variable | Value | Location | Source | Comparison |
|---|---|---|---|---|
| `heading_size_ratio` | 1.2 | `config.yaml:89` | config | heading size relative to the body median |
| `gap_ratio` | 1.5 | `config.yaml:90` | config | gap before a heading |
| `FUZZY_MIN` | 86 | `layout_blocks.py:29` | hard-coded | heading alias match |
| `MAX_HEADING_WORDS` | 6 | `layout_blocks.py:28` | hard-coded | maximum words in a heading |
| `GAP_EM` | 0.7 | `layout_blocks.py:56` | hard-coded | letter-spacing merge |
| Gutter constants | 0.60, 2.0, 0.25, 6, 1.2 | `layout_gutters.py:20-23`, `:94` | hard-coded | used only when `column_gutter_detection` is true |
| `YEAR_MIN` / `YEAR_MAX_AHEAD` | 1950 / +6 | `s4_structure.py:143-144` | hard-coded | accepted year window |
| R10 gap | 180 days | `s4_structure.py` (R10 block, about `:3137`) | hard-coded | `> 180` |
| J3 | 10 words | `s4_structure.py` (about `:3066`) | hard-coded | skills section `< 10` words |
| `proposer_agreement_threshold` | 0.8 | `config.yaml:94` | config | used only when the proposer is enabled (it is off) |

### 19.5 Stage 5, API and job thresholds

| Variable | Value | Location | Source | Comparison |
|---|---|---|---|---|
| `FUZZY_MIN_LEN` | 4 | `s5_normalise.py:125` | hard-coded | `len < 4` means no fuzzy match |
| `max_concurrent_jobs` | 2 | `config.yaml:150` | config | semaphore |
| `job_timeout_seconds` | 900 | `config.yaml:151` | config | `asyncio.wait_for` |
| `upload_rate_per_minute` | 30 | `config.yaml:152` | config | `len(q) >= 30` gives 429 |
| `PREVIEW_MAX_PAGES` / `PREVIEW_MAX_PX` | 4 / 1100 | `previews.py:14-15` | hard-coded | preview limits |

## 20. Scoring

### 20.1 Stage 2: `compute_verdict` (`verdict_engine.py:357-475`)

1. Flags are aggregated per `(rule_id, page)` with the RULES caps (`aggregate_flags`, `rules_engine.py:106`).
2. If any flag belongs to a **hard** rule, the result is QUARANTINE with score 10.0 and that rule only.
3. The weak-injection count adds `INJECTION_WEAK` with weight 1.0 × min(3, number of weak patterns).
4. **Score = the sum, over distinct rule ids, of the RULES weight.** Each rule family counts once, however many times it occurs. A rule missing from RULES falls back to `cfg.weights`, else 1.0.
5. Score ≥ 5.0 gives QUARANTINE, ≥ 2.0 gives REVIEW, otherwise CLEAN. The score is rounded to 2 decimals.

The RULES weights (`rules_engine.py:26-84`):

| Weight | Rules |
|---|---|
| 10.0 (hard) | INJECTION_STRONG, SCAN_INFECTED |
| 8.0 (High) | INVISIBLE_OPACITY, INVISIBLE_RENDER_MODE, NOT_VISIBLE, TEXT_SOURCE, UNCORROBORATED_NOT_VISIBLE, HIDDEN_TEXT, CLIPPED_TEXT, ACTUALTEXT_MISMATCH, UNREADABLE_FONT, HIDDEN_LAYER_TEXT |
| 4.0 (Medium) | COVERED_BY_SHAPE, PRIVATE_USE, MISMATCH, COMPRESSED_TEXT, OVERLAPPING_TEXT |
| 3.0 (Medium) | TINY_FONT, OFF_PAGE, ZERO_WIDTH_CHAR, BIDI_OVERRIDE, HOMOGLYPH_WORD, TAG_CHAR, GARBLED, FONT_ANOMALY, TEXT_EXTRACTION_FAILED, HIDDEN_ANNOTATION |
| 2.0 | NO_EXTRACTABLE_TEXT (Medium), CDR_FAILED (Medium), CDR_APPLIED (Medium), MIXED_SCRIPT (Low), LOW_CONTRAST (Low) |
| 1.0 (Low) | BIDI_CHAR, INJECTION_WEAK, NEEDS_OCR, IMAGE_HEAVY_SCAN, UNCORROBORATED_TEXT_MISMATCH, IMAGE_HEAVY |
| 0.0 (Informational) | COVERED_BY_SHAPE_INFO, ICON_GLYPH, OCR_UNAVAILABLE, NOT_VISIBLE_UNCONFIRMED, FORMAT_CHAR_ARTEFACT, PAGE_OVERFLOW_CLIPPED |

### 20.2 Stage 3: `compute_suspicion` (default, `s3_govern.py:46-79`)

- Each finding adds its **severity** weight: High 5, Medium 2, Low 1, Informational 0.
- Per-rule caps are defined, but they never bind, because the findings were already deduplicated by rule id (see 29.1).
- With `unified_scoring: true`, `compute_suspicion_unified` (`:82-100`) uses the RULES weights instead. It is off by default.
- The two stages use different weight scales. Stage 3 therefore also keeps the Stage 2 status as a floor (`s3_govern.py:286-289`).

### 20.3 Stage 4 attestation confidence

Each field gets confidence = 0.5·required + 0.3·stated + 0.2·traced. This is not a verdict score.

## 21. Fusion

**There is no learned or probabilistic fusion.** The "combination" in the implementation is rule-based:

- **Stage 2:** additive per-family weights, plus hard rules.
- **Stage 3:** findings from Stage 1, Stage 2 and CDR are merged, one per rule id, keeping the higher severity. The tier is max(Stage 3 tier, Stage 2 status).
- **Optional, off by default:**
  - `structure_flags_feed_verdict` adds Stage 4 M-flags, R8 and R9 as Low findings, and can lift only CLEAN to REVIEW (`pipeline.py:369-422`);
  - `structure_proposer_enabled` adds a second structure proposer with an agreement threshold of 0.8.

## 22. Intermediate outputs

| Producer | Object | Persisted? |
|---|---|---|
| Stage 1 | `IntakeContext`, scan findings, an optional sanitized (CDR) artifact | `scan_results` row only when BLOCKED; `version_registry` row |
| Stage 2 | word records with classification and flags, OCR boxes, clean text, Verdict, block records | embedded in the final output (`tokens`, `structure_blocks`, `verdict`) |
| Stage 3 | `FileState` | in the output; GATE_DECISION rows in `append_only_log` |
| Stage 4 | `StructureResult`: sections, lines, fields, labels, rule and manipulation flags, date intervals, conservation ledger, content tree, record root | in the output (`structure_*` fields) |
| Stage 5 | normalised tokens, invariants | in the output; `resume_cache` |
| Jobs | SSE `SubTaskEvent`s; page previews | job results in `job_results`; previews in memory only |

## 23. Final outputs

`Phase1Output` (`app/schemas.py:132-172`) contains:

- `sections`, `tokens`, `verdict` (status, score, rules, reasons, findings) and `file_state`;
- `versions`, `timings_ms` and `prev_hash` (the raw upload sha256);
- `report_hash`, which is the `stage5_root`, and the Ed25519 `signature`;
- `clean_artifact_sha256`, `raw_sha256` and `sanitized_sha256`;
- the `structure_*` fields: record_root, pii_ref, labels, rule_flags, manipulation_flags, date_intervals, conservation_ledger, track, proposer, content_tree and blocks;
- `taxonomy_version`, `negative_pairs_applied`, `unmapped_rate`, `invariants` and `normalised_tokens`;
- `as_of`, `seal_key_id`, `confidence_model`, `normalised_roles` and `stage2_parse_status`.

The output is returned by `POST /phase1` and `GET /jobs/{id}/result`, and is stored in `resume_cache.output_json` and `job_results.output_json`.

## 24. End-to-end data flow

```mermaid
flowchart LR
    F[/"file bytes + filename + upload_id"/] --> PC["precheck<br/>sniff, size, type"]
    PC -- image --> IMG["image_to_pdf"] --> PDF
    PC -- pdf --> PDF["pymupdf.Document"]
    PC -- docx/txt --> NT["text / DOCX runs"]
    PC -- fail --> Q1["QUARANTINE: REJECTED (sealed)"]
    PDF --> SCAN["scan_file: YARA, actions, structure"]
    NT --> SCAN
    SCAN -- infected --> Q2["QUARANTINE: SCAN_INFECTED (sealed)"]
    SCAN --> CACHE{"resume_cache hit?"}
    CACHE -- yes --> OUTC["cached Phase1Output"]
    CACHE -- no --> REG["version_registry → version_id"]
    REG --> PRE["govern_pre (Null services)"]
    PRE --> W["text-layer words"]
    W --> CR["cheap_rules / font_rules"]
    W --> RND["render 150 dpi + text-erased render"]
    RND --> GD["ghost diff + WCAG contrast"]
    RND --> OCR["PaddleOCR det/rec (W2-W4)"]
    W --> RAW["raw-layer diff"]
    CR & GD & OCR & RAW --> CLS["classify_text_layer"]
    CLS --> VD["compute_verdict"]
    CLS --> CT["build_clean_text"]
    NT --> NPV["_non_pdf_verdict + synthetic words"]
    VD & NPV --> POST["govern_post → FileState, audit row"]
    POST -- QUARANTINE --> Q3["sealed QUARANTINE, empty sections"]
    POST -- proceed --> S4["extract_structure"]
    CT --> S4
    S4 --> SK["skill_candidates"] --> NORM["normalise_tokens (taxonomy)"]
    NORM --> BO["build_output"] --> RH["compute_report_hash"] --> SG["Ed25519 seal"]
    SG --> WC["write_cache"] --> OUT[/"Phase1Output"/]
    OUT --> LOGF["LogBatch flush → append_only_log"]
```

## 25. Execution instructions

These commands come from `scripts/dev.sh`, `Makefile` and `pyproject.toml`.

1. Create the Python 3.11 environment. PaddleOCR has no Python 3.14 wheels.

   ```bash
   uv sync --python 3.11
   ```

2. Create `.env` from `.env.example`. Set `DATABASE_URL` and `SEAL_KEY`, which is a base64-encoded Ed25519 private key.

   ```bash
   cp .env.example .env
   ```

3. Start everything: Postgres through docker compose, idempotent DB initialisation, the backend on 127.0.0.1:8000 and the frontend on localhost:5173.

   ```bash
   scripts/dev.sh
   ```

   Stop the backend and frontend with:

   ```bash
   scripts/dev.sh stop
   ```

4. Run the backend alone:

   ```bash
   PYTHONPATH=. .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

5. Run the tests:

   ```bash
   .venv/bin/python -m pytest -q
   ```

6. Run the validation gate, which is the same gate CI runs (`.github/workflows/validate.yml`):

   ```bash
   make validate
   ```

   `make validate-fast` skips the integration and build steps.

7. Optional: set `EGCA_API_KEY` to require the `X-API-Key` header, and `VITE_API_KEY` for the frontend.

On Windows, use `scripts/dev.ps1` and `validate.ps1`.

## 26. Configuration

All runtime settings are in `config/config.yaml`. They are loaded into the `Config` dataclass (`app/config.py`, fields at lines 46-137). The thresholds are listed in section 19.

Feature switches and their default values:

| Key | Default | `config.yaml` line | Effect |
|---|---|---|---|
| `structure_layout_enabled` | true | 88 | geometry-based Stage 4 (false selects the legacy text path) |
| `structure_proposer_enabled` | false | 91 | second structure proposer |
| `structure_content_tree_enabled` | true | 92 | content tree |
| `structure_flags_feed_verdict` | false | 93 | Stage 4 flags can lift CLEAN to REVIEW |
| `verifier_enabled` | false | 106 | `app/verifier.py` L1/L2/L3 after each run |
| `structure_segmentation` | blocks | 140 | `blocks` or `lines` |
| `column_gutter_detection` | false | 141 | gutter-based columns |
| `unified_scoring` | false | 142 | Stage 3 scores with RULES weights |
| `ocr_tiered_witness` | true | 145 | W2/W3 tiers |
| `ocr_batch_enabled` | true | 155 | batched OCR; false also forces the OCR circuit check off (per test `test_adr048_open_issues.py:108-113`) |
| `ocr_second_look_enabled` | true | 156 | second-look regions |
| Stage 3 HTTP services | disabled | 123-129 | version, job and near-duplicate checks |
| `max_concurrent_pages` | 4 | 109 | parallel page work |

Environment variables:

- `DATABASE_URL`;
- `SEAL_KEY`, plus optional `SEAL_PUBLIC_KEY`;
- `EGCA_API_KEY`;
- `VITE_API_KEY` (frontend).

## 27. Dependencies: declared vs imported

**Declared** in `pyproject.toml` (Python ≥ 3.11): cryptography, fastapi, numpy, opencv-python-headless, paddleocr (≥3.0,<4), paddlepaddle (≥3.2.0,<3.3), psutil, psycopg (with binary and pool), pydantic, pymupdf (≥2.1), pytest, python-multipart, pyyaml, rapidfuzz, setuptools, uvicorn, prometheus-client, opentelemetry-api, opentelemetry-sdk, pikepdf, pillow (≥10.0), yara-python and defusedxml. `lxml` is constrained to 6.1.3.

**Imported by the code:** every declared runtime package is imported by `app/` or `stages/`. In addition:

- `pytest` is a test dependency, declared in the main list rather than as a dev extra.
- `setuptools` is declared, but no direct import of it was found in `app/` or `stages/`. Whether a transitive dependency needs it **cannot be verified from the available source code**.

**Frontend:** see section 7. `node_modules/` and `dist/` exist locally but are ignored by git.

## 28. Error handling

| Location | Behaviour |
|---|---|
| Any stage exception in `_phase1_engine` | sealed FAILED output with a reason, logged as DB_ERROR (`pipeline.py:32-38`) |
| Stage 4 exception | not fatal: `STRUCTURE_FAILED` with empty structure, and the run continues (`pipeline.py:736-743`) |
| Audit flush failure | sealed FAILED, `audit_log_unavailable` (`pipeline.py:293-302`) |
| Scanner error | fails closed: the file is BLOCKED |
| OCR failure | recorded as `OCR_UNAVAILABLE` (weight 0). A page that cannot be read gives `PARTIAL`, which forces CLEAN to REVIEW. The circuit breaker opens after 3 failures |
| Stage 3 HTTP services | fail **open**: assume latest, open, not a duplicate (`s3_govern_services.py:35-90`) |
| Errors swallowed silently | `_persist` (`jobs.py:225-226`), previews (`jobs.py:317-318`), progress callback (`pipeline.py:513-516`), DOCX extraction (`pipeline.py:644-646`), the Stage 2 ghost-diff/contrast loop |
| Job timeout | job status `error`, `timeout after 900s`; every subtask emitted as `failed` (`jobs.py:357-363`) |

## 29. Limitations and technical findings

### 29.1 Confirmed problems

Each of these was verified by reading the code. None was fixed, as the task required.

1. **`max_bytes` is missing from the security policy hash.** `_security_policy_hash` reads `max_file_size` (`app/hash.py:87`), but `Config` has no such field; the field is called `max_bytes`. The value hashed is therefore always `None`, so changing `max_bytes` does not change `parser_build_id`.
2. **The SSE stream ends before the final events.** The engine's `record("stage5_normalise")` (`pipeline.py:753`) emits "done" for every normalise subtask, including `seal`, through the progress callback (`progress`, `jobs.py:279-298`). This happens before `build_output` and sealing. `event_stream` stops at the first normalise/seal "done" (`jobs.py:376-381`), so the per-task output events and the final integrity event (`jobs.py:341-356`) are never streamed. The UI still gets the full result from `GET /jobs/{id}/result`.
3. **Stage 3 caps never bind.** `compute_suspicion` caps per rule (`s3_govern.py:56-75`), but `govern_post` already keeps one finding per rule id.
4. **`parse_status` can contradict the tier.** If Stage 3 escalates to QUARANTINE while Stage 2 was not QUARANTINE, `parse_status` stays `PARSED` (`s3_govern.py:292-296`). Only the near-duplicate path corrects it.
5. **The pre-gate cache branch is unreachable.** `govern_pre` is always called with `skip_cache=True` (`pipeline.py:615`). `review_findings` is never read.
6. **CDR, and with it `PRE_GATE_REVIEW`, is effectively unreachable.** CDR runs only for a Medium YARA hit, and no Medium YARA rule exists.
7. **Unused Stage 2 code.**
   - `CORROBORATED_RENDER` (`verdict_engine.py:16`) is never assigned.
   - `HIDDEN_TEXT` and `IMAGE_HEAVY` are registered but never emitted by Stage 2.
   - The `strong_injection` branch of `compute_verdict` (`:393-396`) is unreachable, because `INJECTION_STRONG` is a hard rule that the earlier loop handles.
   - `_render_mode_from_flags` (`rules_engine.py:499`) always returns `None`.
   - `_cpu_page_work` and `_ocr_page_work` (`__init__.py:638`, `:668`) and `flags_append` (`text_extractor.py:15`) are unused.
8. **Stage 3 circuit breakers never persist.** Each `govern_*` call builds a new HTTP service with a fresh `CircuitBreaker`, so breaker state is not kept across uploads. This only matters when the HTTP services are enabled.
9. **The `governance_audit_log` view returns NULLs.** It reads top-level JSON keys that the log nests under `"payload"` (`scripts/init_db.py:103-112` vs `app/log.py:86-91`).
10. **Maintenance scripts can break the audit chain.** `cleanup_ttl` deletes log rows, and the backfill writes `prev_hash = "0"*64` on every row (`init_db.py:179`, `:191-202`). Either breaks `verify_chain`.
11. **Some log columns and kinds are never used.** `version_id` and `signature` in `append_only_log` are always NULL. The kinds SEAL, FILE_STATE_UPDATE, HUMAN_DECISION, TOMBSTONE, CHECKPOINT and PIPELINE_FAILED are allowed but never emitted.
12. **Unused tables.** `parse_runs`, `outbox` and `ocr_health` are created but never used.
13. **Timing gaps.**
    - `stage5_normalise` covers only normalisation, not build, seal, verifier or cache write.
    - For DOCX and TXT, `stage2_verify` reuses the pre-gate start time (`pipeline.py:611`, `:656`).
14. **Verifier L2 is not an exact re-run.** It calls `extract_structure` without `page_sizes` (`verifier.py:262-265`), while the pipeline passes them (`pipeline.py:733`).
15. **The audit tier can differ from the final tier.** The `govern_post` audit row records the tier before `_apply_structure_feed`. This only matters when the feed is enabled.
16. **Stage 1 inconsistencies.**
    - An encrypted PDF is REJECTED, but an encrypted DOCX is BLOCKED.
    - A `.txt` file that starts with `BM` is sniffed as BMP.
    - Images between `max_pixels` and 2 × `max_pixels` are labelled `corrupt_image`.
    - DOCX path traversal is checked twice, under different labels.
    - `version_seq` is always 1.
    - A DB error during registration becomes EXPIRED (sealed as QUARANTINE), while a DB error in the cache lookup becomes FAILED.
    - The pymupdf document is not closed on the DUPLICATE and EXPIRED paths.
17. **Unused Stage 1 code.** `Stage1Error` (`s1_intake.py:26`) is never raised. Several branches in `intake` are unreachable. `scan_stub`, `scan_clamav`, `scan_file_legacy` and `cdr_reconstruct_pdf_full` (`scanner.py:1186`, `:1199`, `:1213`, `:916`) are unused.
18. **Unused Stage 4 and Stage 5 code.**
    - Stage 4: `WordIndex` in the content tree, `_ROLE_KW`, `range_pattern`, `LABEL_CONTRADICTION`, "objective" in SECTION_ORDER.
    - Stage 5: the constants `PROV_PROPOSED_AGREED`, `STATUS_NOT_ACCEPTED` and `STATUS_MISSING` (`s5_normalise.py:26`, `:32-33`).
    - R1 and R8 flags are not deduplicated.
19. **`/phase1` passes an empty `upload_id` through.** It uses `validate_upload_id(upload_id) or upload_id` (`main.py:123`), so `""` stays `""`.
20. **`suspicious_score` is legacy.** It is hashed but never used in a decision.
21. **`scripts/process_resumes.py` references a missing file.** It expects `testinggggggg.zip`, which is no longer present.

### 29.2 Potential problems

These are visible in the code but were not triggered in testing.

- `_audit_sample` (`ocr_gate.py:35-41`): the `while` loop adds `len(sample) % page_count`, which can repeat an index that is already sampled. That would loop forever if the target count `n` could not be reached. At the default `audit_rate=0.05`, `n` is 1, so this was not reachable in testing.
- Two reading-order column algorithms exist: `_assign_columns` at `__init__.py:381` and at `verdict_engine.py:529`. They could disagree.
- A single hidden word that triggers both `NOT_VISIBLE` and `UNCORROBORATED_NOT_VISIBLE` scores 16.0. That double-counts one piece of evidence.
- `cfg.weights` (`config.yaml:38-53`) is effectively unused, because every emitted rule is in RULES.
- The in-memory rate limiter and job store are per process. Running more than one worker would not share them.

### 29.3 Unknown behaviour

- PaddleOCR accuracy on low-quality scans, and its behaviour on other installed versions, **cannot be verified from the available source code or execution artifacts.**
- The behaviour of the Stage 3 HTTP services against a real external service is untested here. They are disabled.

## 30. Unverified behaviour

- **Verifier L1/L2/L3** (`app/verifier.py`) was not executed in this investigation, because `verifier_enabled` is false.
- **The structure proposer** (`structure_proposer_enabled`) was not executed.
- **Gutter detection** (`column_gutter_detection`) and **unified scoring** were not executed end to end.
- **Docker, CI and the frontend build** were not executed in this investigation. Their behaviour is described from the scripts only.
- **Benchmark numbers** in `docs/benchmarks/` and `PROGRESS_REPORT.md` were not re-measured.
- **Test suite:** the last full run in this working session, at HEAD `3701c56`, reported 566 tests, with 556 passed and 10 skipped. That run happened before this document was written and was not repeated for it.

## 31. File-to-function reference

| File | Key functions or classes (line) |
|---|---|
| `app/main.py` | lifespan warm-up (31-47); `/health` (89); `/metrics` (115); `/phase1` (121); `/upload` (136); `/jobs/{id}/events` (154); `/jobs/{id}/result` (171); `/jobs/{id}/pages` (197); `/jobs/{id}/pages/{n}.png` (206); `/audit/log` (216) |
| `app/pipeline.py` | `_ocr_box_to_words` 94; `_clean_words` 132; `_synthetic_words` 157; `_run_verifier` 197; `_non_pdf_verdict` 232; `_with_no_extractable_text` 254; `_finish_batch` 293; `_audit` 305; `_persist_blocked_scan` 313; `_pre_gate_stop_output` 346; `_apply_structure_feed` 369; `_seal_early_exit` 445; `_sealed_failed` 457; `_phase1_engine` 492; `run_phase1` 803; `run_phase1_async` 837 |
| `app/jobs.py` | `STAGE_SUBTASKS` 60; `ENGINE_STAGE_TASKS` 155; `JobManager.create_job` 228; `_emit` 246; `run_pipeline` 266; `progress` 279; `event_stream` 368 |
| `app/security.py` | `require_api_key` 36; `validate_upload_id` 46; `RateLimiter` 54; `mask_audit` 90 |
| `app/circuit_breaker.py` | `CircuitBreaker` 10; `_ocr_breaker_settings` 78; module breakers 88-93 |
| `app/hash.py` | `_security_policy_hash` 76; `parser_build_id` 94 |
| `app/scanner.py` | `YARA_RULES` 21; `magic_byte_check` 241; `encryption_check` 270; `zip_bomb_guard` 317; `pdf_dangerous_actions` 444; `pdf_action_keys` 482; `docx_active_content` 549; `yara_scan` 590; `structural_parse_check` 741; `cdr_reconstruct_pdf_targeted` 848; `cdr_reconstruct_docx` 877; `scan_file` 939 |
| `app/injection.py` | `normalise` 36; `scan` 56; `scan_many` 67; `scan_docx_parts` 95 |
| `stages/s1_precheck.py` | `sanitize_filename` 42; `sniff` 58; `precheck` 90 |
| `stages/s1_image.py` | `sniff_image` 51; `image_to_pdf` 68 |
| `stages/s1_intake.py` | `IntakeContext` 31; `_build_version_id` 102; `_stale_as_of` 107; `intake` 121 |
| `stages/s2_verify/__init__.py` | `_drop_page_overflow` 108; `_process_page` 169; `_w4_pages` 333; `_build_block_records` 418; `classify_with_second_look` 473; `verify_pages` 533; `verify_pages_async` 680 |
| `stages/s2_verify/rules_engine.py` | `RULES` 26; `aggregate_flags` 106; `homoglyph_words` 264; `cheap_rules` 403; `font_rules` 485; `injection_scan` 507 |
| `stages/s2_verify/verdict_engine.py` | `classify_text_layer` 154; `compute_verdict` 357; `build_clean_text` 490 |
| `stages/s2_verify/render_engine.py` | `render_page` 28; `make_text_erased` 39; `ghost_diff` 73; `wcag_ratio` 94; `contrast` 116 |
| `stages/s2_verify/raw_layer.py` | `raw_layer_flags` 73; `_overlap_flags` 112; `_hidden_annotation_flags` 139; `_actualtext_flags` 170; `_ocg_flags` 197 |
| `stages/s2_verify/ocr.py` | `OcrBox` 26; `new_paddle_ocr` 89; `parse_ocr_output` 248; `ocr_image` 281; `ocr_region` 301 |
| `stages/s2_verify/ocr_service.py` | `OCRService` 13; `ocr_timeout_for` 268; `get_ocr_service` 297 |
| `stages/s2_verify/ocr_gate.py` | `_audit_sample` 15; `_determine_regions` 59; `run_ocr_gate` 118 |
| `stages/s2_verify/witness_tiers.py` | `_sample` 162; `run_tiers` 201 |
| `stages/s2_verify/ocr_typography.py` | `annotate` 51; `decide` 63 |
| `stages/docx_text.py` | `_Styles` 93; `extract_docx_text` 220 |
| `stages/s3_govern.py` | `_tier` 34; `compute_suspicion` 46; `compute_suspicion_unified` 82; `govern_pre` 109; `govern_post` 185 |
| `stages/s4_structure.py` | `_parse_date_raw` 439; `_parse_range_pair` 480; `_is_heading_line` 731; `_build_lines` 817; `_classify_lines` 1170; `_canonical_for` 1236; `_segment_sections` 1321; `_segment_sections_blocks` 1499; `_assign_role_org` 1677; `_M_FAMILIES` 2392; `extract_structure` 2729 |
| `stages/layout_blocks.py` | `merge_letter_spacing` 64; `build_blocks` 145; `name_band` 181; `heading_styles` 206; `classify_heading` 247 |
| `stages/layout_gutters.py` | `gutter_breaks` 46; `spanning_words` 97; `page_gutter_breaks` 129 |
| `stages/s5_normalise.py` | `_canonicalize` 146; `normalise_tokens` 183; `skill_candidates` 299; `build_output` 375; `compute_report_hash` 472; `write_cache` 590 |
| `frontend/src` | `App.tsx`; `components/ResultView.tsx` (tabs: Profile, Document, Verification, Sections, Content Tree, Fields, Tokens, Structure, Audit Log, Raw JSON); `lib/api.ts`, `lib/sse.ts`, `lib/explain.ts`; `store/useJobStore.ts` |

## 32. Conclusion

The implementation is a deterministic, rule-based document-trust pipeline. Its one ML component is pretrained PaddleOCR, used as a visual witness, and there is no training anywhere.

Its main strength is that it checks the text layer against what is actually painted on the page:

- ghost-diff render;
- contrast;
- raw-layer diff;
- OCR corroboration.

Every exit is sealed and every decision is written to a hash-chained log.

The scoring has two layers. Stage 2 uses per-family RULES weights with hard rules. Stage 3 uses severity weights and keeps the Stage 2 status as a floor. Both use thresholds of 2.0 (REVIEW) and 5.0 (QUARANTINE). A quarantined document never reaches structuring or normalisation.

The main confirmed defects are listed in section 29.1. The most consequential are:

- the `max_file_size` / `max_bytes` mismatch in the security policy hash;
- the SSE stream ending before the final integrity event;
- the `governance_audit_log` view reading the wrong JSON paths;
- several unreachable branches (pre-gate cache, CDR / PRE_GATE_REVIEW, `CORROBORATED_RENDER`).

None of these affect the verdict on the traced examples. They affect cache invalidation, UI progress and audit reporting.
