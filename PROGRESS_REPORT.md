# EGCA Phase 1 — Progress Report and Issue Register

**Date:** 2026-11-30 · **pipeline_version:** 1.5.0 (rules_version 1.1.0, taxonomy 2.0.0)
**Plan:** "EGCA Phase 1 — Target Architecture & Implementation Plan" (Phases 0 → D, ADR-041 … 044) and
`docs/architecture/EGCA_TARGET_ARCHITECTURE.md`. Fixes after `44421e7`: **ADR-045** (1.4.1, commit `6b0625d`) and
**ADR-046** (1.5.0, this pass: hardening against suspicious resumes, OCR / structure / normalisation fixes) in
`ARCHITECTURE_DECISIONS.md`. Measured on Ubuntu, Python 3.11 venv from `uv.lock` (PaddleOCR 3.4.1 / Paddle 3.2.2,
PP-OCRv5 mobile), 8 CPU cores. This file is the single place for current status; `HANDOVER.md` §3/§5 and
`DEBUGGING_REPORT.md` are older snapshots.

---

## 1. Summary

- **Security (ADR-046):** three independent reviews plus adversarial suites found about 50 issues. All the
  high-impact ones are fixed, each with a regression test. Headlines:
  - **Signatures:** unsigned outputs passed L1.
  - **Unpainted text:** off-page, clipped, hidden-layer and `/ActualText`-remapped text was CLEAN.
  - **Lost text layer:** any PDF with an optional-content layer lost its whole text layer.
  - **Rotation:** a clean rotated page was QUARANTINED.
  - **Injection:** the scanner was bypassed by zero-width characters, lookalikes, letter-spacing and synonyms.
  - **Stage 3:** it downgraded REVIEW to CLEAN.
  - **Active content:** dangerous PDF actions and DOCX remote templates / OLE / macros were not blocked.
  - **Order of checks:** Stage 1 limits ran after the expensive work.
  - **Zip bombs:** one could hide behind stored noise.
  - **Fail-open:** several scanner and pipeline paths failed open.
- **Attacks:** 16 / 16 techniques in the CSV suite (was 11 / 16) and 30 / 30 hand-built cases at or above their
  expected outcome.
- **False positives:** 0 / 120 clean CSV resumes, 0 / 200 random public PDFs, 0 / 50 on your harness (was 29 / 50
  non-CLEAN), 0 / 20 labelled CVs.
- **Speed:** Stage 2 **1.06–1.33 s/page**, down from 4.5–5.8; the ≤ 1.5 target is met.
- **Structure:** jobs COMPLETE 0 → **85 %**, job titles 0 → 89 %, institutions 0 → 93 %, duplicate sections
  1.7 → 0 %.
- **Normalisation:** taxonomy 10 → 358 skills; mapped skills 17 → 72 %.
- **Tests:** 539 collected: 529 passed, 10 skipped without a test DB, 0 failed. The labelled set scores 1.0 on every
  field.
- **Not re-run:** the local 66-CV corpus is no longer on this machine (`testinggggggg/` is gone), so the corpus gate
  in §4 still shows ADR-045 numbers.

---

## 2. Test data used in this pass (none of it committed)

| Set | What | How to run |
|---|---|---|
| CSV suite | `resume_data.csv` (public structured resumes) rendered in 4 layouts with ground truth, plus 16 attack techniques; fictional name / e-mail / phone | `PYTHONPATH=. python scripts/eval/csv_suite.py --n 120 --attacks 3` |
| Attack PDFs | 30 one-technique PDFs with the expected minimum outcome | `PYTHONPATH=. python scripts/eval/attack_pdfs.py` (exit 1 on a miss) |
| Public PDFs | `archive/data/data/*` (2,484 anonymised resumes) | `PYTHONPATH=. python scripts/validate/resume_test_run.py --limit 50` |
| Labelled set | 20 synthetic CVs in `tests/fixtures/eval/` | `PYTHONPATH=. python scripts/eval/eval_labelled.py` |

Output folders `.csv_suite/`, `.attack_pdfs/`, `tmp_resume_stage/` and the inputs `archive/` and `resume_data.csv` are
git-ignored.

---

## 3. Results (full tables: `docs/benchmarks/2026-11-30-adr046.md`)

| Metric | Before (1.4.1) | **1.5.0** | Target | Met? |
|---|---|---|---|---|
| Attack techniques caught (CSV suite) | 11 / 16 | **16 / 16** | all | yes |
| Hand-built attacks at expected outcome | — | **30 / 30** | all | yes |
| False positives, clean CSV resumes | 0 / 60 | **0 / 120** | ≤ 3 false | yes |
| Non-CLEAN on public PDFs (your harness) | 29 / 50 | **0 / 50** | — | |
| Non-CLEAN on 200 random public PDFs | — | **0 / 200** | — | |
| Stage 2 s/page | 4.51 (CSV) / 5.44 (corpus) | **1.06 (CSV) / 1.33 (public)** | ≤ 1.5 | yes |
| Jobs found / COMPLETE (CSV) | 66 / 0 % | **96 / 85 %** | ≥ 85 / ≥ 80 % | yes |
| Education institution / degree (CSV) | 0 / 0 % | **93 / 95 %** | — | |
| Duplicate level-1 sections (CSV) | 1.7 % | **0 %** | ≤ 15 % | yes |
| Skills mapped to the taxonomy (CSV / public median unmapped) | 17 % / 1.0 | **72 % / 0.59** | — | |
| Labelled set, every field | 1.0 | **1.0** | ≥ baseline | yes |

---

## 4. Real-CV corpus gate (ADR-045 numbers, not re-run)

Measured before this pass on the local 66-CV corpus: quarantines 6, all with real hidden-content signals; name
91.7 %; email 96.7 %; phone 90.0 %; duplicate sections 43.3 %; experience entries 63.5 %; entries COMPLETE 25.9 %;
Stage 2 5.44 s/page.

The ADR-046 changes that act on those weak numbers:
- right-aligned dates no longer form a column;
- role and organisation are assigned by lexicon;
- heading-alias false positives are removed;
- every Skills section is read.

To confirm, unzip the corpus to `testinggggggg/` again and run
`PYTHONPATH=. .venv/bin/python scripts/validate/corpus_eval.py testinggggggg`.

---

## 5. Status by phase

| Phase | Status |
|---|---|
| 0 Safety + baseline | Done |
| A Intake + false positives | Done. ADR-046: Stage 1 limits before work, active-content and injection hardening, zip-bomb caps |
| B Tiered witness | Done. ADR-046: raw-layer diff, ActualText, overlap / annotation, rotation, OCG text layer, page-break overflow, empty-read scopes. **Speed target met** (1.06–1.33 s/page) |
| C Layout + structure | Done. ADR-046: phantom date column, entry parser rewrite, education, heading aliases, date formats, DoS fixes. C7 gutter columns stay off (not re-measured on the real corpus) |
| D Data model + governance | Done. ADR-046: unsigned outputs fail L1; Stage 3 never downgrades; security policy in the cache key |

---

## 6. Issue register

### This pass (ADR-046)

| # | Issue | Severity | Status |
|---|---|---|---|
| N19 | Empty signature passed L1 (verdict could be rewritten) | **Critical** | FIXED |
| N20 | Off-page / clipped / OCG-off / ActualText text CLEAN | **Critical** | FIXED (raw-layer diff) |
| N21 | `get_ocgs()` misuse dropped the whole text layer of layered PDFs | High | FIXED |
| N22 | Rotated clean page QUARANTINED | High | FIXED |
| N23 | Injection scan bypassable; `system:` false hits in DOCX | High | FIXED (`app/injection.py`) |
| N24 | Weak injection score ignored | Medium | FIXED |
| N25 | Stage 3 downgraded REVIEW → CLEAN | High | FIXED |
| N26 | Dangerous PDF actions / URI schemes not blocked | High | FIXED |
| N27 | DOCX remote template / altChunk / OLE / macros not detected | High | FIXED |
| N28 | Stage 1 page / size limits after full render | High (DoS) | FIXED |
| N29 | Zip bomb behind stored noise | Medium | FIXED |
| N30 | Fail-open: YARA error, audit-seal failure, Stage 4 crash; ScanFinding TypeError | Medium | FIXED |
| N31 | Cache key ignored the security policy | Medium | FIXED |
| N32 | ZERO_WIDTH_CHAR false positives (encoding artefact; 28 / 50 public CVs REVIEW) | High (FP) | FIXED |
| N33 | Bidi overrides, all-Cyrillic lookalikes, squeezed glyphs (`Tc` / `Tz`), sub-3 pt text not caught | Medium | FIXED |
| N34 | W3 confirmed hidden words by substring / near-invisible pixels | Medium | FIXED |
| N35 | Mismatch rule silently weighted by fallback; finding severity ≠ registry | Medium | FIXED (explicit) |
| N36 | Page-break overflow lines → NOT_VISIBLE / TEXT_SOURCE (public CVs quarantined) | High (FP) | FIXED |
| N37 | Empty OCR read judged as TEXT_SOURCE | High (FP) | FIXED |
| N38 | Right-aligned dates formed a phantom column (no dated entries) | **Critical** (extraction) | FIXED |
| N39 | Role / org by position; date-first layouts; non-bold headers dropped | High | FIXED |
| N40 | Degree stored as institution | High | FIXED |
| N41 | Job titles / body lines opened sections; aliases missing | High | FIXED |
| N42 | Date formats ("Since", "Till Date", `03-2018`, `Jan2019` …); month regex matched "Marketing" | Medium | FIXED |
| N43 | Super-quadratic "Present" pass; quadratic e-mail regex; unbounded gutter scan / date cache | High (DoS) | FIXED |
| N44 | Taxonomy of 10 skills; over-broad aliases | High | FIXED (2.0.0, 358 skills) |
| N45 | Stage 2 slow (W3 sample on full lines, unsorted batches, network model check, taxonomy re-parsed) | High | FIXED (≤ 1.5 s/page) |

### Earlier (ADR-045)

N1–N18, all fixed: punctuation, section bounds, letter-spacing, furniture, header band, migration 003, owner
versions, cache `as_of`, word geometry, W2/W3 OCR fixes, punctuation NOT_VISIBLE, gate false alarms, SyntaxWarning,
stale tests, ADR-044 claim, corpus privacy. See `ARCHITECTURE_DECISIONS.md` ADR-045.

---

## 7. Running it (Linux)

```bash
uv sync --python 3.11          # once: Python 3.11 env (PaddleOCR has no 3.14 wheels)
scripts/dev.sh                 # Postgres + init DB + backend :8000 + frontend :5173
scripts/dev.sh stop
```

Tests: `PYTHONPATH=. .venv/bin/python -m pytest tests -q` (add
`TEST_DATABASE_URL=postgresql://postgres:password@localhost:5432/egca_test` for the Postgres-marked tests).
Regenerate the taxonomy after editing it: `python scripts/build_taxonomy.py`.

---

## 8. Remaining work (priority order)

1. **Re-run the real-CV corpus gate** with 1.5.0 when the corpus is available again (§4), then re-decide C7 (gutter
   columns) and D2 (unified scoring) on it.
2. **Real Word / Google Docs / LaTeX exports.** The public set is all wkhtmltopdf output, so the false-positive rate
   on other producers is unmeasured beyond the 66-CV gate. ActualText / overlap thresholds are the ones to watch.
3. **DOCX hidden text by style** (`w:vanish` inherited from a style) and DOCX textbox duplication (review findings,
   not fixed).
4. **API hardening** (outside the pipeline): no authentication / rate limit; client-supplied `upload_id` is the
   version owner; `/audit/log` is public; unbounded background jobs.
5. **Seal canonicalisation:** NFC is applied to the serialised JSON; `default=str`; NaN is allowed; no domain tag in
   the seal payload. Changing these alters every hash, so they need a versioned migration.
6. **Glyph-remapped fonts** (ToUnicode remap) are caught only when a W3 sample or another flag reads the line. A
   targeted check (per-font OCR spot check) would make this deterministic.
7. Dead / legacy config keys (`suspicious_score`, `scan_poll_*`, `cdr_*`); `ocr_circuit_*` keys ignored
   (hard-coded in `circuit_breaker.py`).
