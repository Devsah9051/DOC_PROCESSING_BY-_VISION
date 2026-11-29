# Stage 2: Verify

Core verification layer — text extraction, rule scanning, render/ghost-diff/contrast, OCR fallback, verdict computation.

## Responsibilities
- Extract text-layer words with color, size, opacity, font
- Apply cheap rules (tiny font, opacity, render mode, off-page, zero-width)
- Apply font rules (Type3/custom fonts)
- Render page at configured DPI; create text-erased copy
- Ghost diff detection (NOT_VISIBLE)
- Contrast detection (LOW_CONTRAST)
- OCR gate for scanned pages and anomalies
- Match text-layer words to OCR boxes
- Injection scan
- Compute verdict: CLEAN / REVIEW / QUARANTINE
- Capped scoring: per-rule caps on findings prevent formatting-only rules from triggering QUARANTINE
- Stage 3 sole tier authority: Stage 2 `verdict.status` feeds into `compute_suspicion()`; M2-M5 manipulation flags can lift CLEAN→REVIEW but never QUARANTINE alone
- Compute block_hash per block (Section 4.2 hash chain)
- Compute clean_artifact_sha256 = clean_hash of all block hashes
- Word records carry typography (size, bold, color, font) for Stage 4 layout detection
- Clean text preserves line breaks (\n between lines grouped by page + y), column reading order (XY-cut: columns left-to-right, lines top-to-bottom within each column)

## Submodules
- `__init__.py` — `verify_pages()`, `verify_pages_async()` orchestrator (~375 lines)
- `text_extractor.py` — `_extract_text_words()`, `_word_id()`, `_image_area_ratio()`
- `rules_engine.py` — `cheap_rules()`, `font_rules()`, `injection_scan()`, `scan_document_texts()`, `RULES` registry, `aggregate_flags()`
- `render_engine.py` — `render_page()`, `make_text_erased()`, `ghost_diff()`, `contrast()`, `_crop()`, `PDF_REDACT_*` constants
- `ocr_gate.py` — `run_ocr_gate()`, `_determine_regions()`, `_audit_sample()`
- `ocr.py` — `ocr_region()`, `ocr_image()`, `OcrBox`, `OcrUnavailable` (PaddleOCR engine)
- `ocr_service.py` — `OCRService` singleton, circuit breaker, `batch_ocr_page()`
- `injection_scanner.py` — `scan_injection_sources()` (metadata, links, annotations)
- `verdict_engine.py` — `classify_text_layer()`, `compute_verdict()`, `build_clean_text()`, `excluded_findings()`, `MatchedWord`, `VERIFIED`, `CORROBORATED_RENDER`, `OCR_ONLY`, `MISMATCH`, `TEXT_ONLY`, `NOT_VISIBLE`
- `rules.py`, `render.py`, `verdict.py` — re-export shims (backward compatibility)

## OCR Service Contract (`ocr_service.py`)
- `OCRService()` — thread-safe singleton (double-checked locking)
- `warm_up()` — pre-load PaddleOCR model; call at FastAPI lifespan startup
- `batch_ocr_page(image_rgb, regions, page)` → `List[OcrBox]` — one inference per page. Raises `OcrUnavailable` on engine failure (no silent `[]`)
- `health_check()` → `dict` — `{ready, model_loaded, circuit_state, failures, total_calls}`
- Circuit breaker: 3 failures → 30s open → empty results (text-layer fallback)
- Config: `ocr_timeout`, `ocr_circuit_failure_threshold`, `ocr_circuit_open_seconds`, `ocr_batch_enabled`

## Spec Coverage
See `checkpoints/stage2_verify.md` for full spec gap analysis.
