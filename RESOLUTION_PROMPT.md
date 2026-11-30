# ROLE: Resolve the architecture-review findings (ADR-039). Additive, flag-gated where verdicts change, no data loss.

## CONTEXT
Repo: DOC_PROCESSING_BY-_VISION (FastAPI + React, 5-stage résumé/JD pipeline). HEAD 7aed1e3, branch master in sync
with origin. Suite: 296 tests (293 passed, 3 skipped). Already applied and pushed: ADR-036 (P0), ADR-037 (P1/P2),
ADR-038 (OCR witness). Single engine: app/pipeline.py::_phase1_engine, driven by run_phase1 / run_phase1_async.
Reference corpus: testinggggggg/*.pdf (66 PDFs, local only, never commit). Read target files before editing.
Do NOT redo ADR-036/037/038 items. OUT OF SCOPE: API authentication / access control for /audit/log.

Measured baseline on the 66-PDF corpus (reproduce these first, then re-measure after each phase):
- Stage 1 BLOCKED by a High YARA rule: 61/66 (zip_path_traversal_high alone: 61). Only 1 real High finding
  (CV_AkilalLeticia.pdf: real `/S /Launch` action).
- Other High YARA hits: 9, of which 8 false (`/AA` matches `/AAAAAA+Font` subset names; `/JS`, `VBA` match random
  bytes inside compressed streams).
- MIXED_SCRIPT fires on 54/66 (accented Latin counted as a second script).
- COVERED_BY_SHAPE fires on 48/66 (full-page background rect painted BEFORE text intersects every word);
  with z-order + >=50% coverage: 18/66.
- page.get_drawings() is called once per WORD: 5-9 s wasted per page.
- Full-page PaddleOCR: detection 0.6 s, recognition 21-28 s (PaddleOCR 2.10 on Paddle 3.3, oneDNN disabled by the
  ADR-038 workaround); ocr_timeout=30 s does not bound latency (ThreadPoolExecutor `with` block waits anyway).

## GUARDRAILS
- ADDITIVE ONLY (optional fields, new tables, new config keys). No deletion of tables/columns/output fields/files
  or of any hybrid scanner layer (ADR-002/003/017); dead functions may be removed.
- FLAG-GATED (default OFF) for any change that alters verdicts beyond the four false-positive fixes in P0, which are
  approved as direct bug fixes. State each new flag's default in config.yaml AND app/config.py (they must match).
- PRESERVE: deterministic hashing; single append-only hash-chained log + advisory lock (ADR-013); config
  thresholds (ADR-015); Stage 3 never downgrades a Stage 2 QUARANTINE; Stages 4/5 read only clean words;
  real /Launch, /JavaScript, /EmbeddedFiles, /XFA, /RichMedia, /AA actions must still BLOCK.
- ATTEST-ALL-DATA: new output fields -> compute_report_hash (S5) + record_root (S4) where structural; round floats.
- APPROVED to edit: app/scanner.py (YARA rule scoping), stages/s2_verify/rules_engine.py (MIXED_SCRIPT,
  COVERED_BY_SHAPE), stages/s2_verify/ocr_service.py, ocr_gate.py, ocr.py, __init__.py (OCR items),
  stages/s2_verify/verdict_engine.py (column detection). Do not change other Stage 1/2 logic.
- Package installs/downgrades (item 5) need explicit user confirmation before running.
- Keep all tests green; add >=1 test per item; update the real test count in docs.
- Verify: DATABASE_URL=postgresql://postgres:password@localhost:5432/egca PYTHONPATH=. .venv/bin/pytest
  (pytest testpaths = ["tests"]). No force-push, no amend, no secrets staged.

## P0 - False positives that quarantine clean documents (direct fixes)
1. YARA zip traversal (app/scanner.py:169 zip_path_traversal_high). Restrict to ZIP containers: condition
   `uint32(0) == 0x04034b50` and a path pattern `/\.\.[\/\\]/` inside local-file-header names; never evaluated on
   PDF/TXT. Keep the zipfile entry check (scanner.py:348) as the authoritative ZIP layer.
   Test: clean PDF containing ".." bytes in a stream -> not BLOCKED; DOCX with "../evil" entry -> BLOCKED.
2. High PDF YARA rules (scanner.py:37 /JS, :98 /AA, :141 VBA, :152 DDEAUTO).
   - Run the PDF action rules against decompressed object dictionaries (pymupdf doc.xref_object(x,
     compressed=False) for every xref, plus trailer/catalog) in addition to raw bytes, with PDF-delimiter-aware
     patterns: `/AA[\s/<\[(]`, `/JS[\s/<\[(]`, `/JavaScript[\s/<\[(]`, `/Launch[\s/<\[(]` etc.
   - Raw-byte matches of these names count only when the same key is confirmed in an object dictionary
     (raw layer kept as a signal, recorded as Informational when unconfirmed).
   - VBA / DDEAUTO rules apply only to DOCX/OLE containers (vbaProject.bin, DDEAUTO in document.xml fields).
   Test: `/BaseFont /AAAAAA+Raleway` -> no finding; real `/AA <<...>>` and `/S /Launch` -> BLOCKED; CV text
   "Excel VBA" in a PDF -> no finding; `/JavaScript` inside a compressed object stream -> BLOCKED (new coverage).
3. MIXED_SCRIPT (stages/s2_verify/rules_engine.py:117-149). Treat Basic Latin + Latin-1 + Latin Extended
   (A/B, Additional) as ONE script; ignore digits/punctuation; flag only Latin mixed with Cyrillic/Greek/other
   letter scripts inside one word (homoglyph attacks).
   Test: "Étudiant", "Systèmes", "naïve" -> no flag; "Pаypal" (Cyrillic а) -> flag.
4. COVERED_BY_SHAPE (rules_engine.py:200-213).
   - Call page.get_drawings() ONCE per page (cache on the page object / pass in), not per word.
   - Flag only filled shapes painted AFTER the word (drawing seqno > the word's span seqno from
     page.get_texttrace()), opaque (fill_opacity >= 0.95), covering >= 50% of the word bbox.
   - Raise the finding only if the render witness (ghost-diff/contrast) also says the word is not visible;
     otherwise record it as Informational evidence (weight 0).
   Test: background panel drawn before text -> no flag; white rect drawn over text -> flag (and NOT_VISIBLE).
   Perf test: page with 500 words calls get_drawings() exactly once.
Acceptance P0 (corpus re-measure, script under scripts/validate/, results not committed):
   Stage 1 BLOCKED <= 1/66 (CV_AkilalLeticia only); MIXED_SCRIPT on <= 3/66; COVERED_BY_SHAPE High/Medium on
   <= 18/66 and only where the render witness agrees; Stage 2 time per page reduced by the get_drawings saving.

## P1 - OCR witness speed and parity
5. OCR environment alignment. Detect the PaddleOCR/Paddle pair at startup and log it in /health. Propose (ask the
   user first) ONE of: paddlepaddle 2.6.x with paddleocr 2.10, or paddleocr 3.x with paddlepaddle 3.x, so oneDNN
   works. Keep the ADR-038 oneDNN-off workaround ONLY for the unsupported pair. Record before/after per-page
   OCR time on 3 corpus CVs.
6. Real OCR timeout (stages/s2_verify/ocr_service.py:78). Use a long-lived single-worker executor owned by
   OCRService; on timeout return immediately (do not wait in a `with` block), mark the page OCR-failed, and let
   the worker finish in the background (drop its result). Model load happens in warm_up(), outside the timeout.
   Test: fake OCR sleeping 3 s with ocr_timeout=0.5 -> call returns in < 1 s.
7. Audit sampling (ocr_gate.py:24 `n = max(1, ...)`). Add `ocr_audit_min_one_page` (default true = current
   behaviour). When false, sample per DOCUMENT by sha256 against audit_rate (deterministic), so ~5% of
   documents get an audit OCR. Pages needing OCR (no text layer / erase failed / flagged words) are unaffected.
   Test: flag off -> deterministic ~audit_rate fraction over 1000 synthetic shas; flag on -> unchanged.
8. Async OCR parity (stages/s2_verify/__init__.py _ocr_page_work). Async must call the same
   OCRService.batch_ocr_page (timeout + circuit breaker + same evidence) as sync, run in the thread pool.
   Test: stub at the OCRService level only (not ocr_region) -> sync and async produce identical
   clean_artifact_sha256 and report_hash; verifier L3 passes for async-produced outputs.

## P2 - Contradictions between ADRs and code
9. ADR-028 ProcessPool. Either wire _cpu_page_work (ghost diff + contrast) into verify_pages_async via
   process_pool (numpy arrays only, no pymupdf objects cross processes) or remove the unused ProcessPoolExecutor
   from app/main.py and correct ADR-028. Choose by benchmark (scripts/benchmark_stage2.py); record numbers.
10. Seal key id (app/seal.py:54). Add optional SEAL_PUBLIC_KEY (base64) and a key_id = first 16 hex of
    sha256(public key). Add Phase1Output.seal_key_id (additive, included in the signed payload). Verifier uses
    SEAL_PUBLIC_KEY when set (independent of the private key), else derives as today. Old rows without key_id
    still verify. Test: wrong public key -> L1 fails; matching key -> passes.
11. Reproducible verification. Add Phase1Output.as_of (ISO date of the upload's as_of, used by R8/Present) and
    include it in compute_report_hash. Verifier L2 must run offline from a stored output: use output.as_of and
    rebuild clean words from output.tokens (clean_text = tokens grouped into lines). Test: L2 passes from a
    stored output JSON with no in-memory context; changing as_of changes report_hash.
12. Near-duplicate check (stages/s3_govern.py:266). Pass the real clean_artifact_sha256 into govern_post and on
    to is_near_duplicate. Test: stub service sees the real hash; near-dup on a CLEAN doc sets REVIEW (not
    REVIEW_HOLD on CLEAN tiers that stay CLEAN).
13. One scorer (ADR-032). Add `unified_scoring` (default false). When on, Stage 3 compute_suspicion uses the
    RULES registry weights/caps from stages/s2_verify/rules_engine.py (same as Stage 2) instead of the separate
    severity weights; thresholds unchanged; Stage 3 still never downgrades a Stage 2 QUARANTINE. Reasons must
    report the same score Stage 2 used. Test: with flag on, S2 and S3 totals match for 5 fixture verdicts.
14. CDR docstring (scanner.py:574): document that targeted CDR removes annotations only and is dormant for PDFs
    while all PDF Medium rules are Informational. No behaviour change.
15. Real SSE progress (app/jobs.py). Engine accepts an optional progress callback; emit running/done per stage
    with real timings from _phase1_engine (both drivers); map "canonicalise"/"provenance_status"/"relations"
    to normalised_tokens. Test: events arrive in stage order with non-identical timings.

## P3 - Reliability and efficiency
16. Upload size cap (app/main.py:92,105). Stream UploadFile in chunks and reject with 413 above max_bytes
    before buffering the whole body. Test: max_bytes+1 -> 413, nothing reaches intake.
17. Background jobs (app/main.py:113, app/jobs.py). Keep strong references to tasks (set + done-callback),
    add job TTL eviction (config job_ttl_seconds, default 3600) and drop file bytes after the run. Persist
    results in a NEW table job_results(job_id, upload_id, sha256, status, output_json, created_at) so
    /jobs/{id}/result survives restarts. Test: task kept until done; evicted after TTL; result readable from DB.
18. Non-blocking endpoints: /health and /audit/log run DB calls via asyncio.to_thread. Test: heartbeat keeps
    ticking while a slow DB stub runs.
19. Log write batching (app/log.py). Add append_log_many(entries) writing one upload's entries in ONE
    transaction under the existing advisory lock, preserving per-entry prev_hash chaining and order; the engine
    buffers its entries and flushes once per upload (and on every terminal path). Chain verification unchanged.
    Test: verify_chain passes after batched writes; entries count and order identical to unbatched.
20. Cache path. Audit cache hits (kind GATE_DECISION decision CACHE_HIT, tier from the cached verdict) and read
    the cache once per upload (Stage 1 result reused by the Stage 3 pre-gate). Test: one cache read, one audit.
21. Two-column reading order (stages/s2_verify/verdict_engine.py:488-496 _assign_columns,
    stages/s4_structure.py:673). Add `column_gutter_detection` (default false): detect columns per page from
    vertical whitespace gutters (x-projection of word boxes, gutter >= 2x median char width spanning >= 60% of
    the text height); group lines by y-centre relative to font height instead of 10 pt buckets.
    Test: synthetic two-column page and CV_GhandiAli -> each column read top-to-bottom; experience section
    contains its own entries. Hashes may change only with the flag on.
22. Dead code: remove app/pipeline.py::_fail_closed (unused) or route a path through it.
23. Postgres-backed tests: add a `postgres` marker (skipped when DATABASE_URL is unreachable) covering
    cache_insert/cache_get with parser_build_id, scan_result_insert_full, audit_insert through append_log,
    every LOG_ENTRY_KINDS value, append_log_many + verify_chain, job_results.

## PER STEP
Implement -> add test -> run suite -> next. Commit per phase (P0, P1, P2, P3) with clear messages.
Re-run the corpus measurement script after P0 and P1 and paste the numbers into the commit message.

## AFTER ALL
Full suite (incl. postgres marker if the DB is reachable) + `cd frontend && npm run build`; add ADR-039
(false positives, OCR speed/parity, contradictions resolved, reliability) and correct ADR-027/028/029/032 and the
seal docstring; update README/ADR/checkpoint test counts to the real number; `git add` only intended files (no
.env, no debug_*.png, no testinggggggg*, no %test%, no RESOLUTION_PROMPT.md); `git push origin master` (no
force); restart the server if running; clear resume_cache (hashes change); report items fixed, corpus numbers
before/after, test count, commit hashes, branch sync.

## ACCEPTANCE
- Corpus: Stage 1 BLOCKED <= 1/66 (the real /Launch file); no High finding from font names or random stream
  bytes; real actions (incl. inside compressed object streams) still BLOCK.
- MIXED_SCRIPT no longer fires on accented Latin; COVERED_BY_SHAPE only for shapes painted over text and
  confirmed by the render witness; get_drawings() once per page.
- OCR: timeout returns on time; with the aligned environment a full page OCRs in < 10 s on the reference CPU;
  async and sync use the same OCR service and give identical report_hash with service-level stubs.
- Verifier: L1 with a separately configured public key; L2 passes offline from a stored output; key id sealed.
- Near-dup receives the real clean hash; unified scoring available behind a flag; SSE shows real stage timings.
- Uploads over max_bytes rejected before buffering; jobs survive restarts and are evicted by TTL; endpoints
  don't block the loop; one log transaction per upload with the chain still verifying; cache hits audited.
- All tests green; docs synced; pushed. No capability, data or hybrid layer removed.
