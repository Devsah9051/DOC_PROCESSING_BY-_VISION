# EGCA Phase 1 — Handover (state as of 2026-11-30, updated after ADR-045)

> **Update (ADR-045, after commit `44421e7`):** Phases 0, A, B and C are committed and pushed (`44421e7` is on
> `origin/master`). The open issues listed below for Phase C (letter-spacing, section-bounds regression) and
> the broken Phase D1 registration are fixed in the working tree — see `PROGRESS_REPORT.md` (single source of
> truth for status) and ADR-045. §3 and §5 below are the pre-fix snapshot, kept for history.

Read this first, then `docs/architecture/EGCA_TARGET_ARCHITECTURE.md` (the approved design) and
`ARCHITECTURE_DECISIONS.md` (ADR-001 … ADR-040; ADR-041 … ADR-044 are being written by the current task).

---

## 1. What the project is

A FastAPI + React pipeline that turns a résumé / job-description file (PDF, DOCX, TXT) into verified,
structured, normalised, **sealed** data. It does not judge candidates.

| Stage | Code | Job |
|---|---|---|
| 1 Intake | `stages/s1_intake.py`, `stages/s1_precheck.py` (new), `app/scanner.py` | size/type/filename checks, YARA + structural scan, conditional CDR, version registry |
| 3 pre-gate | `stages/s3_govern.py::govern_pre` | version / job / cache checks |
| 2 Verify | `stages/s2_verify/*` | text layer (W0), render witness ghost-diff (W1), OCR witness tiers (W2/W3 new, W4 full OCR), rules, verdict, `clean_text` |
| 3 post-gate | `govern_post` | suspicion tier; **never downgrades a Stage 2 QUARANTINE** |
| 4 Structure | `stages/s4_structure.py`, `stages/layout_blocks.py` (new), `stages/layout_gutters.py` | lines, columns, blocks, sections, content tree, rule flags, `record_root` |
| 5 Normalise + seal | `stages/s5_normalise.py`, `app/seal.py` | skills taxonomy, `report_hash`, Ed25519 signature |

Orchestrator: `app/pipeline.py::_phase1_engine` (one generator engine, sync + async drivers).
Verifier: `app/verifier.py` (L1 hash+signature, L2 offline reproduce + provenance, L3 Stage 2 re-read).
Log: `app/log.py` single append-only hash-chained table + advisory lock, one transaction per upload.

## 2. Non-negotiable rules (from the user's briefs)

- **Additive only**: never delete tables, columns, output fields, scanner layers, files or legacy hash recipes.
- Preserve: deterministic hashing; single append-only log; config thresholds (ADR-015); Stage 3 never
  downgrades S2 QUARANTINE; Stages 4/5 read only clean words; every word has a witness, every negative
  finding is confirmed.
- Verdict changes only where a brief says "APPROVED verdict change"; prove others identical with the corpus diff.
- New sealed fields are hashed **only when present**; bump `pipeline_version` when sealed output changes.
  Stored 1.0.0 / 1.1.0 / 1.2.0 / 1.3.0 rows must still pass L1 (tests cover this).
- `Config()` must equal `config/config.yaml` for every key (test `tests/test_phase0_hygiene.py`).
- **Corpus** `testinggggggg/*.pdf` (66 real CVs) is local only: never commit, never print names/emails.
  Commit only aggregates to `docs/benchmarks/`.
- Never stage `.env`, `debug_*.png`, `testinggggggg*`, `%test%`, `*_PROMPT.md`. No force-push, no amend.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## 3. Git state

- Branch `master`. **Now pushed to origin up to `44421e7`** (Phase 0, 0.4 and A+B+C in one commit, plus the
  validation gate). ADR-045 fixes: uncommitted working tree (see `PROGRESS_REPORT.md`).
- (pre-`44421e7` snapshot:) Pushed to origin up to `af7047d`.
- Local, **not pushed**: `b9e242f` Phase 0, `7ea4445` Phase 0.4 PDF fixtures fix.
- Working tree (uncommitted): **Phase A + Phase B + Phase C (in progress)** all mixed in the same files
  (see §5). Commit per phase was the plan; the remaining option is one commit per phase by staging the
  phase-specific files, or one combined commit — decide and say so in the message.
- `git stash list`: `stash@{0}` and `stash@{1}` are the **user's** older WIP — do not pop or drop.
- Worktrees used for frozen gate runs (safe to remove with `git worktree remove`):
  `%TEMP%\claude\…\scratchpad\wt_p0` (Phase 0 code) and `…\wt_A` (Phase A snapshot, uncommitted files copied in).

## 4. How to run

```powershell
# tests (Postgres-marked tests need a DB whose name ends in _test; dev DB is never touched)
$env:TEST_DATABASE_URL = "postgresql://postgres:<pw>@localhost:5433/egca_test"
$env:PYTHONPATH = "."; .venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider -W ignore
# corpus gate (DB stubbed; aggregates only) + labelled synthetic set
.venv\Scripts\python.exe -W ignore scripts\validate\corpus_eval.py testinggggggg --labelled --json out.json --md docs\benchmarks\<date>-<phase>.md --phase "<name>"
.venv\Scripts\python.exe scripts\validate\verdict_diff.py before.json after.json   # per-doc verdict diff (sha256 keys)
.venv\Scripts\python.exe -W ignore scripts\eval\eval_labelled.py                    # precision/recall on tests/fixtures/eval
.venv\Scripts\python.exe scripts\docs\config_table.py --write                       # regenerate README config table
powershell -ExecutionPolicy Bypass -File scripts\restart.ps1                         # restart backend :8000 + frontend :5173
cd frontend; npm run build
```
- Dev DB: `.env` `DATABASE_URL` → `localhost:5433/egca` (Docker, Postgres 16, **no WAL archiving / no backups**).
  `egca_test` database was created for tests.
- Run corpus gates **alone** (no other CPU work) — timings and OCR timeouts are load-sensitive. Run each gate
  from a frozen worktree if you keep editing the main tree (modules imported lazily would pick up edits).

## 5. Current task: "Implement EGCA target architecture ADR-041..044, phases 0 → D"

Status per sub-phase (be honest in the final report; never claim unrun results):

### Phase 0 — DONE, committed (`b9e242f`, `7ea4445`)
0.1 `.env` loader no-op under pytest; Postgres tests use only `TEST_DATABASE_URL` (skip if unset, fail hard
unless `*_test`, see `tests/pg_guard.py`); dev-DB snapshot test `tests/test_zz_dev_db_untouched.py`.
0.2 pikepdf / yara-python / defusedxml declared; `lxml==6.1.3` held via `[tool.uv] constraint-dependencies`.
0.3 config parity fixed. 0.4 20 synthetic CVs `tests/fixtures/eval/` (generator `scripts/eval/generate_eval_set.py`).
Baseline gate (`docs/benchmarks/2026-11-30-phase0-baseline.md`): verdicts CLEAN 37 / REVIEW 5 / QUARANTINE 24;
Stage 2 median 8.19 s/page; name 59.5 %, spurious sections median 3, duplicate canonical 71.4 %,
experience entries 52.8 %, entries COMPLETE 45.1 %. Labelled P/R: sections 1.0/0.90, bounds 1.0/0.85,
subsections 0/0, entry org 1.0/0.861, role 1.0/0.806.

### Phase A — CODE DONE, tests green, gate NOT yet passed, NOT committed (pipeline_version 1.3.0)
- A1 `stages/s1_precheck.py` (target check order, basename sanitising, extension allowlist, type_mismatch,
  DOCX `../` → BLOCKED zip_path_traversal, not_docx, TXT BOM/UTF-16/binary). 20-case table
  `tests/test_phaseA_intake.py`. Original filename only in audit (`FILENAME_SANITISED` GATE_DECISION).
- A2 `stages/docx_text.py` (paragraph text; vanish/specVanish/webHidden → HIDDEN_TEXT, near-white →
  LOW_CONTRAST, sz < 2×tiny_font_max_pt → TINY_FONT, comments → DOCX_COMMENT Informational, all injection
  scanned); `app/pipeline.py::_non_pdf_verdict`.
- A3 `rules_engine.is_icon_glyph_word` → ICON_GLYPH (weight 0); PRIVATE_USE / GARBLED / NOT_VISIBLE never on glyphs.
- A4 NO_EXTRACTABLE_TEXT (Medium → REVIEW), OCR_UNAVAILABLE (Informational). A5 CDR failure keeps original +
  CDR_FAILED (Medium), never rasterises. A6 `Phase1Output.stage2_parse_status` sealed (≥1.3.0), `/health`
  "degraded" on OCR warm-up failure, F4/F5 real page sizes + `structure_margin_pt` / `structure_max_pt_per_char`.
  A7 docs: ADR-003 `/OpenAction` correction, checklist paths, generated README config table.
- Old tests updated to the new spec (short <32-byte inputs lengthened, unsafe filenames now sanitised).
- Gate run (frozen `wt_A`): QUARANTINE 24 → 13 (target ≤ 8 **not met**); verdict diff: 13 changed
  (10 QUARANTINE→CLEAN, explained by ICON_GLYPH / NOT_VISIBLE removals; 1 CLEAN→REVIEW NO_EXTRACTABLE_TEXT).
  **Caveat: that run overlapped other CPU work → Stage 2 median 21.9 s/page and 5 docs with OCR_UNAVAILABLE
  (timeouts) — re-run the Phase A gate alone before trusting or committing its numbers.**
  Labelled set unchanged vs baseline (no regression).

### Phase B — CODE WRITTEN, unit tests green, gate NOT run, NOT committed
- `stages/s2_verify/witness_tiers.py` (W2 detection every page, W3 batched recognition of selected lines:
  flagged / unboxed / not-visible / sha256 K-sample (`ocr_sample_lines_per_page` 8) / orphan detection boxes).
  **W3 crops the W2 detection boxes** (padded text-layer crops misread bold lines — verified).
- `OCRService.detect_text` / `recognize_crops` (same executor, timeout, circuit breaker); `tiers_supported()`.
- NOT_VISIBLE deferred: finding only if W3 cannot read the word, else `NOT_VISIBLE_UNCONFIRMED` (Informational).
- W4 (full OCR) only for pages with too little text layer / erase failure (+ audit page if
  `ocr_audit_min_one_page`, now default **false**). Config: `ocr_tiered_witness: true`, `ocr_det_model`,
  `ocr_rec_model`. Sync and async share the code. Tests `tests/test_phaseB_tiers.py` (9, fakes at service level).
- TODO: run the gate alone (target born-digital Stage 2 median ≤ 1.5 s/page, quarantines ≤ 3/66 each explained,
  scans still OCRed, L1–L3 on 5 corpus files); investigate remaining quarantines (one smoke doc: W3 could not
  read a NOT_VISIBLE word + LOW_CONTRAST → still QUARANTINE — check if real).

### Phase C — IN PROGRESS, NOT committed (pipeline_version 1.4.0 already set in config)
- `stages/layout_blocks.py`: C1 letter-spacing merge, C2 blocks, C3 heading styles (2 levels, wrapped
  headings), C4 name band, C5 `classify_heading` (alias / contains / fuzzy / style → `other`).
- `s4_structure._segment_sections_blocks` (used when `structure_segmentation: blocks`, default; `lines` = legacy).
  Section records: new optional fields on `app/schemas.Section` (dumped only when set →
  legacy hashes unchanged). `Phase1Output.structure_blocks` sealed (≥1.4.0, also in `record_root`).
  New aliases: languages, interests, volunteering. Content tree skips child heading lines.
- Labelled set after the W3 fix: sections 1.0/0.963, **bounds 1.0/0.45 (was 0.85 — regression to fix)**,
  subsections 1.0/1.0, entry org 1.0/0.986, role 1.0/0.917, start/end 1.0/0.986.
- Known issues: letter-spaced merge fails on "P R OF I L E" (two-letter tokens) and "EDUCATI ON";
  section_bounds drop (eval checks first+last truth line inside ONE predicted section — likely sections split
  or the heading/child handling); full suite NOT yet re-run with Phase B+C (run it first).
- TODO C6 entry segmentation on blocks; C7 `column_gutter_detection` default ON once experience-section
  count ≥ columns-off baseline (36); C8 frontend sub-sections + block highlight (`frontend/src/components/ContentTree.tsx`).
- Gate targets: name ≥ 90 %, spurious median ≤ 1, duplicate canonical ≤ 15 %, experience entries ≥ 85 %,
  COMPLETE ≥ 80 % (corpus with text + labelled set).

### Phase D — NOT STARTED
D1 `scripts/migrations/003_owner_aware_versions.sql` + owner-aware version lookup / cache key (test: two owners
never share a version_id or cached output). D2 unified_scoring corpus diff report; default if clean.
D3 ADR-041 (Phase 0+A), ADR-042 (B), ADR-043 (C), ADR-044 (D) in `ARCHITECTURE_DECISIONS.md`; README /
checklists / test counts synced (README still says 394; real count after Phase A was 459 in the main tree).
After D: `npm run build`, push `master` (no force), final report per sub-phase with before/after gate numbers.

## 6. Gotchas learned the hard way

- **Dev audit log was truncated once** by an old test (ADR-040 incident). The guard now prevents it; keep it.
- `uv sync` removes packages not in the lock. opencv-python-headless and opencv-contrib-python (PaddleX
  requirement) share `cv2/`; removing one broke `cv2` and OCR failed **silently** (eval numbers looked
  plausible but wrong). If `cv2.IMREAD_COLOR` is missing: `uv sync --reinstall-package opencv-python-headless`.
- OCR stack: paddleocr 3.4.1 + paddlepaddle 3.2.2 (oneDNN on). Paddle 3.3 crashes in oneDNN; paddle 2.6 needs
  numpy 1.x. pyyaml floor is 6.0.2 (PaddleX pin). Mobile PP-OCRv5 det/rec models; ~6 s/page full-page OCR.
- Bash heredocs in this environment mangle backslashes (`\\n` → newline, NUL bytes). Write edit scripts with
  a file-writing tool and run them; use `Edit` for files with regexes.
- Files use CRLF on checkout; exact-string replacements must allow for that (Python universal newlines OK).
- Stage 4 dataclasses (`DateInterval`, `ManipulationFlag`) were once hashed by `repr`; 1.2.0+ hashes dicts,
  older rows are recomputed through the dataclass repr (`s5_normalise._struct_items`). Don't change that.
- When adding a sealed field: add to schema (optional), to `ATTEST_BY_VERSION` in `s5_normalise.py`, to the
  verifier's `_fields_newer_than` exclusion, and make legacy test helpers exclude it.
- The user's `testinggggggg/` and many untracked scratch files in the repo root are theirs — leave them.

## 7. Key files for the in-flight work

`stages/s1_precheck.py`, `stages/docx_text.py`, `stages/s2_verify/witness_tiers.py`,
`stages/s2_verify/{__init__,ocr_service,ocr,ocr_gate,rules_engine,verdict_engine}.py`, `stages/layout_blocks.py`,
`stages/s4_structure.py` (`_segment_sections_blocks`, `_attest_content_tree`), `stages/s5_normalise.py`
(`ATTEST_BY_VERSION`), `app/{pipeline,schemas,verifier,seal,config,main}.py`, `config/config.yaml`,
`scripts/validate/{corpus_eval,verdict_diff,stub_db}.py`, `scripts/eval/*`, tests `tests/test_phase*`.
