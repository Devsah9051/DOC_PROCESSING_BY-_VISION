# Stage 2: Verify — Checkpoint Log

## Overview
**Files:** `stages/s2_verify/__init__.py`, `stages/s2_verify/text_extractor.py`, `stages/s2_verify/rules_engine.py`, `stages/s2_verify/render_engine.py`, `stages/s2_verify/ocr_gate.py`, `stages/s2_verify/injection_scanner.py`, `stages/s2_verify/verdict_engine.py`, `stages/s2_verify/ocr.py`, `stages/s2_verify/rules.py` (shim), `stages/s2_verify/render.py` (shim), `stages/s2_verify/verdict.py` (shim)
**Pipeline Role:** Core verification — text-layer extraction, rule scanning, render/ghost-diff/contrast, OCR fallback, text/OCR matching, injection scanning, verdict computation.
**Dependents:** `app/pipeline.py:verify_pages()` call.

---

## Purpose
- Extract text-layer words with color, size, opacity, font, hidden-layer info
- Apply cheap rules (tiny font, opacity, render mode, off-page, zero-width, bidi, tag, mixed-script, private-use, garbled)
- Apply font rules (Type3/custom fonts → FONT_ANOMALY, garbled)
- Render page at configured DPI; create text-erased copy for ghost diff
- Compute ghost diff → NOT_VISIBLE detection
- Compute WCAG contrast → LOW_CONTRAST detection
- OCR gate: full page / audit sample / problem words / image regions
- Match text-layer words to OCR boxes by IoU + fuzzy threshold → VERIFIED/MISMATCH/TEXT_ONLY/OCR_ONLY
- Injection scan on text, metadata, links, annotations → INJECTION_STRONG / weak patterns
- Compute verdict: strong injection → QUARANTINE; weighted score → REVIEW; else CLEAN
- Build clean_text from VERIFIED + OCR_ONLY words in reading order

---

## Current State

### `stages/s2_verify/__init__.py` — `verify_pages()`
Returns block records, flags, matched words, OCR-only words, clean_text, verdict, parse status.

---

## Applied Patches (All Complete)

| # | File | Change | Reason |
|---|------|--------|--------|
| 1 | `stages/s2_verify/__init__.py` | Removed duplicate page-processing block | Block was doubled |
| 2 | `stages/s2_verify/__init__.py` | Changed render condition from `has_text_layer` to `words` | Ghost diff/contrast must run on any page with text |
| 3 | `stages/s2_verify/__init__.py` | Fixed OCR loop: `full_images[pno]` instead of `page_images[pno][0]` | None for pages without text layer |
| 4 | `stages/s2_verify/render.py` | `add_redact_rect` → `add_redact_annot` | PyMuPDF API |
| 5 | `stages/s2_verify/render.py` | `_int_color` handles list/tuple color values | PyMuPDF span color can be list |
| 6 | `stages/s2_verify/rules.py` | `int(word.get("flags", 0))` guarded against list type | `int()` on list raises TypeError |
| 7 | `stages/s2_verify/verdict.py` | Case-insensitive weight lookup | Config keys lowercase, rule IDs UPPER_SNAKE |
| 8 | `stages/s2_verify/rules.py` | Added COVERED_BY_SHAPE rule | Text covered by white rect |
| 9 | `stages/s2_verify/rules.py` | Added `\u00b7` to ZERO_WIDTH chars | PyMuPDF converts `\u200b` to `\u00b7` |
| 10 | `stages/s2_verify/text_extractor.py` | NEW: extracted _extract_text_words, _word_id, _image_area_ratio from __init__.py | Component decomposition (ADR-026) |
| 11 | `stages/s2_verify/rules_engine.py` | NEW: moved all code from rules.py | Component decomposition (ADR-026) |
| 12 | `stages/s2_verify/render_engine.py` | NEW: moved all code from render.py + _crop from __init__.py | Component decomposition (ADR-026) |
| 13 | `stages/s2_verify/ocr_gate.py` | NEW: extracted OCR gate logic + _audit_sample from __init__.py | Component decomposition (ADR-026) |
| 14 | `stages/s2_verify/injection_scanner.py` | NEW: extracted hidden-source scanning from __init__.py | Component decomposition (ADR-026) |
| 15 | `stages/s2_verify/verdict_engine.py` | NEW: moved all code from verdict.py (import updated to rules_engine) | Component decomposition (ADR-026) |
| 16 | `stages/s2_verify/__init__.py` | Slimmed to ~95-line orchestrator importing from components | Component decomposition (ADR-026) |
| 17 | `stages/s2_verify/rules.py` | Converted to re-export shim → rules_engine | Backward compatibility |
| 18 | `stages/s2_verify/render.py` | Converted to re-export shim → render_engine | Backward compatibility |
| 19 | `stages/s2_verify/verdict.py` | Converted to re-export shim → verdict_engine | Backward compatibility |
| 20 | `stages/s2_verify/ocr_service.py` | NEW: OCRService class — thread-safe singleton, batch OCR, circuit breaker, health check | OCR architecture redesign (ADR-027) |
| 21 | `stages/s2_verify/ocr_gate.py` | Updated run_ocr_gate to use batch_ocr_page instead of per-region ocr_region | OCR architecture redesign (ADR-027) |
| 22 | `app/main.py` | Lifespan calls ocr_service.warm_up(); /health includes OCR status | OCR architecture redesign (ADR-027) |
| 23 | `app/circuit_breaker.py` | NEW: CircuitBreaker class + 5 pre-configured instances (ocr, render, db, version, job) | OCR architecture redesign (ADR-027) |

---

## Configuration Dependencies (`config/config.yaml`)
| Key | Default | Used In |
|-----|---------|---------|
| `dpi` | 150 | render_page, make_text_erased |
| `contrast_min` | 1.5 | contrast low_contrast threshold |
| `min_ink` | 0.02 | ghost_diff not_visible threshold |
| `ghost_diff_threshold` | 40 | ghost_diff diff threshold |
| `ocr_margin` | 4 | crop margin around word bbox |
| `iou_threshold` | 0.30 | classify_text_layer IoU match |
| `fuzzy_threshold` | 85 | classify_text_layer fuzzy match |
| `tiny_font_max_pt` | 6.0 | cheap_rules TINY_FONT |
| `suspicious_score` | 5.0 | compute_verdict status threshold |
| `weights` | various | compute_verdict per-rule weights |
| `audit_rate` | 0.05 | audit_sample deterministic page sampling |

---

## Test Coverage
**File:** `tests/test_s2_verify.py`
| Test | Function | Status |
|------|----------|--------|
| `test_tiny_font_flagged` | cheap_rules TINY_FONT | PASS |
| `test_zero_width_flagged` | has_zero_width | PASS |
| `test_mixed_script` | mixed_script | PASS |
| `test_garbled_ratio` | garbled_ratio | PASS |
| `test_private_use` | has_private_use | PASS |
| `test_injection_strong` | injection_scan strong | PASS |
| `test_injection_weak` | injection_scan weak | PASS |
| `test_font_anomaly_type3` | font_rules FONT_ANOMALY | PASS |
| `test_ghost_diff_not_visible` | ghost_diff identical images | PASS |
| `test_contrast_low` | contrast white-on-white | PASS |
| `test_wcag_ratio` | wcag_ratio black-on-white | PASS |
| `test_classify_verified` | classify_text_layer VERIFIED | PASS |
| `test_classify_ocr_only` | classify_text_layer OCR_ONLY | PASS |
| `test_classify_text_only` | classify_text_layer TEXT_ONLY | PASS |
| `test_compute_verdict_strong_injection` | compute_verdict QUARANTINE | PASS |
| `test_compute_verdict_clean` | compute_verdict REVIEW | PASS |
| `test_compute_verdict_suspicious` | compute_verdict QUARANTINE | PASS |

**File:** `tests/test_pipeline.py` (integration via Stage 2)
- Multiple integration tests pass

---

## Known Issues & Remaining Tasks

| Issue | Severity | Details | Fix Needed |
|-------|----------|---------|------------|
| PaddleOCR model download | HIGH | First OCR run downloads models; may be slow offline | Pre-download models |
| Off-page text clipped | MEDIUM | PyMuPDF returns empty for text outside page rect | Test fixture needs in-page bbox |
| Zero-width char conversion | MEDIUM | PyMuPDF converts `\u200b` to `\u00b7` | Added `\u00b7` to ZERO_WIDTH set |
| Covered text ghost diff | MEDIUM | White rect may leave ink > threshold | Added COVERED_BY_SHAPE rule |
| Duplicate processing block | FIXED | Was doubling all flags per page | RESOLVED |
| `has_text_layer` → `words` | FIXED | Ghost diff/contrast now runs on any page with words | RESOLVED |
| OCR `orig=None` crash | FIXED | `full_images[pno]` used instead of `page_images[pno][0]` | RESOLVED |

---

## Next Steps
1. Pre-download PaddleOCR models
2. Tune `min_ink` and `ghost_diff_threshold` on real documents
3. Add OCR confidence threshold filtering
4. Implement frame splitting per Section 6.2

---

## Relevant File Links
- `stages/s2_verify/__init__.py` — verify_pages() thin orchestrator
- `stages/s2_verify/text_extractor.py` — _extract_text_words, _word_id, _image_area_ratio
- `stages/s2_verify/rules_engine.py` — cheap_rules, font_rules, injection_scan
- `stages/s2_verify/render_engine.py` — render_page, make_text_erased, ghost_diff, contrast, _crop
- `stages/s2_verify/ocr_gate.py` — run_ocr_gate, _determine_regions, _audit_sample
- `stages/s2_verify/ocr.py` — ocr_region, ocr_image
- `stages/s2_verify/injection_scanner.py` — scan_injection_sources
- `stages/s2_verify/verdict_engine.py` — classify_text_layer, compute_verdict, build_clean_text
- `stages/s2_verify/rules.py` — re-export shim → rules_engine
- `stages/s2_verify/render.py` — re-export shim → render_engine
- `stages/s2_verify/verdict.py` — re-export shim → verdict_engine
- `config/config.yaml` — Stage 2 config keys
- `tests/test_s2_verify.py` — unit tests
- `tests/test_pipeline.py` — integration tests

---

## Checkpoint Status
**Status:** OPERATIONAL (with environment-related test caveats)
**Last Verified:** 2026-11-29 — All unit tests pass; 296 total tests (394 passed, 0 skipped with a reachable DB)
**Next Review:** When PaddleOCR models are pre-downloaded or thresholds retuned

**ADR-038 (2026-11-29):** OCR witness fixed — PaddleOCR 2.x/3.x compatibility, same-page line-vs-word matching, OCR availability only where OCR ran, region scopes, second look (`ocr_second_look_enabled`). Full-page CPU OCR (~33 s/page) exceeds the default `ocr_timeout` (30 s) on the reference machine.
