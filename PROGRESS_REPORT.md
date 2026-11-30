# EGCA Phase 1 — Progress Report and Issue Register

**Date:** 2026-11-30 · **Base commit:** `44421e7` · **pipeline_version:** 1.4.1 (was 1.4.0)
**Plan:** "EGCA Phase 1 — Target Architecture & Implementation Plan" (Phases 0 → D, ADR-041 … 044) and
`docs/architecture/EGCA_TARGET_ARCHITECTURE.md`. All fixes in this pass are **ADR-045** in `ARCHITECTURE_DECISIONS.md`.
Measured on Ubuntu, Python 3.11 venv built from `uv.lock` (PaddleOCR 3.4.1 / Paddle 3.2.2, PP-OCRv5 mobile),
local 66-CV corpus (never committed). This file is the single place for current status; `HANDOVER.md` §3/§5 and
`DEBUGGING_REPORT.md` are older snapshots.

---

## 1. Summary

- `44421e7` brought Phases 0, A, B, C, a Phase D migration and a validation gate. It also brought failing tests, a
  section-bounds regression, a migration that broke every upload once applied, and several bugs that only show with
  real OCR and real CVs. All of them are fixed (ADR-045, 15 items), with regression tests.
- The biggest single fix: **word boxes were an equal split of each PDF span**, so every word's position was approximate.
  OCR matching, the render witness, columns and entry spans all worked on wrong geometry. Words now use the real
  character boxes.
- **Corpus (66 real CVs):** quarantines 24 (Phase 0) → 11 (pulled code) → **6**. Each of the 6 has a real
  hidden-content signal, and none is a pipeline artefact (§3). CVs with extracted text: 60/66.
- **Labelled synthetic set (20 CVs), real OCR:** precision 1.0 / recall 1.0 on every field.
- **Tests:** 487 collected: 478 passed, 9 skipped without a test DB, 0 failed. The 6 Postgres-marked tests pass
  against `egca_test`.
- **App runs locally:** `scripts/dev.sh` (Postgres + backend :8000 + frontend :5173). Upload → sealed result verified
  in the browser.

---

## 2. Corpus gate (66 real CVs, aggregates only)

Full table: `docs/benchmarks/2026-11-30-adr045.md`.

| Metric | Phase 0 baseline | Pulled `44421e7` | **ADR-045** | Plan target | Met? |
|---|---|---|---|---|---|
| Quarantined | 24 | 11 | **6** (all explained) | ≤ 3 false | yes: 0 false, 6 with real signals |
| CLEAN / REVIEW | 37 / 5 | 51 / 4 | **54 / 6** | — | |
| Docs with extracted text | — | 55 | **60** | — | |
| Name found | 59.5 % | 90.9 % | **91.7 %** | ≥ 90 % | yes |
| Email / phone found | — | 96.4 / 85.5 % | **96.7 / 90.0 %** | ≥ 98 % | no |
| Spurious sections (median / mean) | 3 | 1 / 2.55 | **1 / 1.17** | ≤ 1 | yes |
| Docs with duplicate canonical sections | 71.4 % | 52.7 % | **43.3 %** | ≤ 15 % | no |
| Experience entries (docs with the section) | 52.8 % | 55.1 % | **63.5 %** | ≥ 85 % | no |
| Entries COMPLETE | 45.1 % | 30.8 % | 25.9 % | ≥ 80 % | no |
| Stage 2 s/page (median / p95) | 8.19 | 5.95 / 12.8 | **5.44 / 12.4** | ≤ 1.5 | no |

**D2 — `unified_scoring`:** the corpus diff changes 2 verdicts, REVIEW → QUARANTINE (MISMATCH 4 + TINY_FONT or
ZERO_WIDTH 3 = 7 ≥ 5). The diff is not clean, so per the plan it **stays off** (opt-in).
**C7 — `column_gutter_detection`:** with it on, duplicates fall to 28.3 %, experience entries rise to 73.8 % and
COMPLETE to 37.0 %, but an experience section is found in only 42 docs vs 52 with it off. The plan's condition
(experience sections ≥ the columns-off count) is not met, so it **stays off**.

---

## 3. The 6 remaining quarantines

| # | Signals | Assessment |
|---|---|---|
| 1 | SCAN_INFECTED: real `/Launch` action | genuine, BLOCKED at Stage 1 |
| 2 | NOT_VISIBLE + LOW_CONTRAST on real words | hidden / low-contrast text |
| 3 | NOT_VISIBLE + LOW_CONTRAST: near-white line at the page edge | hidden text |
| 4 | INVISIBLE_OPACITY | zero-opacity text |
| 5 | TINY_FONT + ZERO_WIDTH_CHAR | hiding technique |
| 6 | FONT_ANOMALY + LOW_CONTRAST + MISMATCH | consistent with a remapped font |

Whether each is an actual attack is a reviewer's decision; none is caused by icon glyphs, thin punctuation, or OCR
crop / scope errors any more.

---

## 4. Status by phase

| Phase | Status |
|---|---|
| 0 Safety + baseline | Done (`b9e242f`, `7ea4445`) |
| A Intake + false positives | Done. A3 side effect (punctuation dropped) fixed. Gate: quarantines 6 ≤ 8 ✓ |
| B Tiered witness | Done and fixed for real OCR (dedupe, box ownership, crop clamp, scope). False-quarantine goal met. **Speed not met:** 5.4 s/page vs ≤ 1.5 |
| C Layout + structure | C1–C6 done; letter-spacing, furniture, header band and word geometry fixed; **C7 stays off** (condition not met); **C8 done** (Sections tab tree + block highlight). Structure targets partly met (§2) |
| D Data model + governance | D1 fixed (owner-aware versions, migration-safe registration, as_of-aware cache; verified on Postgres 16). D2 measured, stays off. D3 done |

---

## 5. Issue register (all items found in this pass)

| # | Issue | Severity | Status |
|---|---|---|---|
| N1 | `\|` / dashes removed from clean text | High | FIXED (ADR-045 #1) |
| N2 | Section-bounds recall 0.85 → 0.45 | High | FIXED: 1.0 |
| N3 | Letter-spaced headings not merged | Medium | FIXED (#3) |
| N4 | Repeated body line removed as page furniture | Medium | FIXED (#4) |
| N5 | Full-width header cut at the column break (both column methods) | Medium | FIXED (#2, #12) |
| N6 | Migration 003 + `ON CONFLICT (sha256, track)` → every upload EXPIRED | **Critical** | FIXED (#5), verified on Postgres 16 |
| N7 | Two owners shared one version | High | FIXED (#5) |
| N8 | Cache returned another day's `as_of` | Medium | FIXED (#6) |
| N9 | **Word boxes = equal split of the span** | **Critical** (root cause) | FIXED (#10) |
| N10 | W2 duplicate detection boxes → line twice in clean text | High | FIXED (#11a) |
| N11 | Detection box shared by two lines; next line's ascenders in the crop ("2020 - 2023" → "2020 3") | High | FIXED (#11b, c) |
| N12 | Padded W3 scope judged the next line → TEXT_SOURCE on a clean CV | High | FIXED (#11d) |
| N13 | Lone `:` / `.` → NOT_VISIBLE → 9 clean CVs quarantined | High | FIXED: informational |
| N14 | Validation-gate false alarms (W-001, SC-002, LK-001) and CR-001 | — | FIXED (#7) |
| N15 | `app/scanner.py` SyntaxWarning | Low | FIXED (#8) |
| N16 | Stale / environment-dependent tests | Low | FIXED (#9, #13) |
| N17 | ADR-044 claimed "Implemented" | Docs | FIXED (correction note) |
| N18 | Corpus zip and folder not git-ignored (personal data) | High (privacy) | FIXED (`.gitignore`) |

---

## 6. Running it (Linux)

```bash
# once: Python 3.11 env from the lock file (PaddleOCR has no Python 3.14 wheels)
uv sync --python 3.11
# start Postgres (docker compose), init DB, backend :8000, frontend :5173
scripts/dev.sh
# stop backend + frontend
scripts/dev.sh stop
```

Tests: `PYTHONPATH=. .venv/bin/python -m pytest tests -q`. Add
`TEST_DATABASE_URL=postgresql://postgres:password@localhost:5432/egca_test` for the Postgres-marked tests.
Corpus gate (local corpus in `testinggggggg/`): `PYTHONPATH=. .venv/bin/python scripts/validate/corpus_eval.py testinggggggg`.

Dev DB backup taken before migration 003 was applied: `~/egca_backups/egca-before-adr045-*.dump`
(restore with `pg_restore`).

---

## 7. Remaining work (priority order)

1. **Stage 2 speed (5.4 s/page vs ≤ 1.5).** W2 detection runs on every page and W3 recognises flagged + 8 sampled
   lines; profile per tier on the corpus and reduce the sample / batch better.
2. **Entries COMPLETE (26 %) and experience entries (63.5 %).** Entry segmentation on blocks needs work on real
   templates. Column detection helps entries but loses experience sections (fix that, then enable C7).
3. **Duplicate canonical sections (43 %):** repeated labels under the same level-1 section should become children.
4. **`UNCORROBORATED_TEXT_MISMATCH` in 17 docs** (weight 4, never quarantines alone): inspect for remaining OCR
   matching misses.
5. Dead config keys (COMPAT-CFG-003); OCR model pre-download for air-gapped deployments (BUG-009).
