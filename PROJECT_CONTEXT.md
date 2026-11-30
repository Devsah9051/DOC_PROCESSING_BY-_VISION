# EGCA — Project Context for an incoming AI model

Read in this order:
1. **This file** — what the project is, how it got here, what was decided and why, how the owner works.
2. **`HANDOVER.md`** — live status of the task in flight (Phases 0 → D), gate numbers, gotchas, commands.
   It is maintained by the session doing the work; treat it as the source of truth for current state.
3. **`docs/architecture/EGCA_TARGET_ARCHITECTURE.md`** — the approved target design (local copy).
   The owner's shared version, with diagrams and the implementation prompt, is the Claude Doc
   "EGCA Phase 1 — Target Architecture & Implementation Plan" (https://claude.ai/artifact/KZjr2RLCqwekGur1MMPG57).
4. **`ARCHITECTURE_DECISIONS.md`** — ADR-001 … ADR-040 (+ ADR-041 … 044 being written).

Snapshot taken 2026-11-30. Verify everything below against `git log`, `git status` and the code before acting.

---

## 1. What EGCA is

A FastAPI + React pipeline that turns an uploaded résumé or job description (PDF, DOCX, TXT) into verified,
structured, normalised and cryptographically **sealed** data. It detects hidden or manipulated text
(prompt injection, white text, covered text, remapped fonts) and records evidence for every word. It does
**not** score or rank candidates (that is an undesigned "Part II").

Pipeline (one engine, `app/pipeline.py::_phase1_engine`, driven by `run_phase1` and `run_phase1_async`):

| Order | Stage | Main code | Output |
|---|---|---|---|
| 1 | Intake | `stages/s1_intake.py`, `stages/s1_precheck.py`, `app/scanner.py` | READY / REJECTED (malformed) / BLOCKED (hostile) |
| 2 | Stage 3 pre-gate | `stages/s3_govern.py::govern_pre` | version, job and cache checks |
| 3 | Verify | `stages/s2_verify/*` | witnessed words, findings, `clean_text`, Stage 2 verdict |
| 4 | Stage 3 post-gate | `govern_post` | CLEAN / REVIEW / QUARANTINE (never downgrades a Stage 2 QUARANTINE) |
| 5 | Structure | `stages/s4_structure.py`, `stages/layout_blocks.py`, `stages/layout_gutters.py` | lines, blocks, sections, content tree, rule flags, `record_root` |
| 6 | Normalise + seal | `stages/s5_normalise.py`, `app/seal.py` | skills taxonomy, `report_hash`, Ed25519 signature |

Supporting pieces: `app/verifier.py` (L1 hash + signature, L2 offline reproduction + provenance, L3 Stage 2
re-read), `app/log.py` (single append-only hash-chained log, advisory lock), `app/jobs.py` + `app/main.py`
(upload, SSE progress, results), `frontend/` (React; Content Tree tab shows provenance and highlights sources).

The core security idea is the **Visual-Witness model**: a word only counts if a witness corroborates it
(render ghost-diff, contrast, OCR), and text that is in the PDF's text layer but not visibly rendered is
isolated as evidence, never passed downstream. Stages 4 and 5 read only corroborated ("clean") words.

---

## 2. Environment

- Windows 11, repo at `C:\Users\devsa\OneDrive\Desktop\EGCA WORKING`, Python venv `.venv` (Python 3.11, uv).
- Remote: `github.com/Devsah9051/DOC_PROCESSING_BY-_VISION`, branch `master`. Push without force only when the
  owner asks or a brief says to.
- Dev Postgres in Docker on `localhost:5433`, database `egca`; tests use a separate `egca_test`. Credentials
  live in `.env` (never commit it). The dev DB has **no backups** (see §6).
- OCR: paddleocr 3.4.1 + paddlepaddle 3.2.2, PP-OCRv5 *mobile* det/rec models cached in `~/.paddlex`.
  Paddle 3.3 crashes in oneDNN; do not upgrade casually.
- Corpus: `testinggggggg/` = 66 real CVs (PDF) + images. **Personal data**: never commit, never print names,
  emails or file names from it; commit only aggregate numbers to `docs/benchmarks/`.
- Many untracked scratch files in the repo root (`debug_*.py/png`, `test_*.py` at root, `%test%`,
  `*_PROMPT.md`) belong to the owner — leave them and never stage them.

---

## 3. How the owner works (follow this)

- Sends long structured briefs ("ROLE / GUARDRAILS / PHASES / ACCEPTANCE"), often pasted, sometimes written
  by another AI. Check every claim in a brief against the code before acting; several past briefs had stale
  baselines or claims that were not true at HEAD.
- Wants: real root causes, measured numbers (never invented), small verified changes, one commit per phase,
  clear final report (what changed, tests, commits, branch sync, blockers).
- Standing guardrails from every brief: additive only; flag-gated (default off) for verdict changes unless the
  brief says "APPROVED"; deterministic hashing; single audit log; config thresholds unchanged; `Config()` must
  equal `config.yaml`; legacy sealed rows must keep verifying; no force-push, no amend, no secrets staged.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Ask before: pushing (unless the brief says push), destructive DB actions, package installs/downgrades,
  editing Stage 1/2 logic not named in the brief.

---

## 4. History (what was done, in order)

| When | Commit(s) | What |
|---|---|---|
| ≤ 2026-11-29 | up to `34639b3` | Original 5-stage pipeline, ADR-001 … 035, 210 tests |
| 2026-11-29 | `6081fb2` (ADR-036) | P0 review fixes: S3 never downgrades S2 QUARANTINE; S4/S5 read only clean words; OCR-only docs; header block kept; content tree; DOCX/TXT line geometry; S5 keeps stated skills, `normalised_tokens` sealed; verifier fixed; async audit parity |
| 2026-11-29 | `6741e02`, `74b095a` (ADR-037) | P1/P2: pre-gate order + lifecycle states, real `parser_build_id` cache key, R8/R9/R10 date rules, honest ledger, exact word links, M1–M5 mapping, flagged verdict feed, real proposer, **single sync/async engine** |
| 2026-11-29 | `a6889f9` … `82f5941` (ADR-038) | OCR witness: PaddleOCR 2.x/3.x compatibility, same-page line-vs-word matching, OCR coverage, second look; date false positives; async off the event loop; canonical seals (1.1.0) |
| 2026-11-29/30 | `a9bb64c` … `af7047d` (ADR-039, ADR-040) | YARA scoping (61/66 clean PDFs had been BLOCKED by a `..` rule), MIXED_SCRIPT and COVERED_BY_SHAPE false positives fixed; supported OCR pair; Phase 0/1 multi-column layout + line-driven content tree; sealed `as_of` + seal key id, typed-entry attestation (STATED/DERIVED, completeness, spans, confidence), offline L2; near-dup hash, unified scoring flag, reliability work; real SSE progress; gutter columns (flag) — pipeline_version 1.2.0 |
| 2026-11-30 | `b9e242f`, `7ea4445` (ADR-041 Phase 0, not pushed) | Test-DB guard, declared deps, config parity, 20 synthetic labelled CVs + corpus gate scripts |
| 2026-11-30 | uncommitted | Phases A, B, C of the target architecture in progress — see `HANDOVER.md` §5 |

---

## 5. Key measurements behind the current plan (2026-11-30, HEAD `af7047d`, corpus of 66 PDFs)

- **Speed:** Stage 2 is 99% of end-to-end time; ~7 s per born-digital page with a warm model, of which OCR
  recognition is 85% (~70 ms per line). OCR detection is only 0.3 s per page; DPI 100 vs 150 makes no
  difference. Stages 1, 3, 4, 5 take 0.02–0.09 s. Conclusion: recognise fewer lines (tiered witness), not a
  different OCR engine (Tesseract not installed and weaker; RapidOCR/EasyOCR/docTR not cheaper per line).
- **Stage 1 hostile inputs:** 11 of 20 handled correctly (empty files and mismatched extensions accepted,
  `../../etc/passwd.pdf` kept as the "safe" filename, ZIP-not-DOCX marked infected, UTF-16 rejected).
- **False quarantines:** 21 of 66 quarantined, ~18 falsely — 7 by 4–6 icon-font glyphs (PRIVATE_USE +
  GARBLED), ~10 by thin glyphs (`–` `·` `.`) or a single word marked NOT_VISIBLE by the ghost-diff.
- **DOCX/TXT:** never injection-scanned (a TXT saying "ignore all previous instructions" got only REVIEW);
  DOCX hidden/white/tiny runs reached clean text.
- **Structure (35 docs with text, column detection on):** name found 80%, duplicate canonical sections in 77%
  of docs, spurious sections median 2, experience entries in ~67% of docs with that section, entries COMPLETE 64%.
- These are proxies ("found", not "correct"). Phase 0.4 added a synthetic labelled set for true precision/recall.
- Targets and the realistic ceiling (rules-only ≈ 85–90% structural accuracy) are in the architecture doc.

---

## 6. Incidents and hard lessons

- **ADR-040 incident:** an old test (`tests/test_log_chain.py`) truncated `append_only_log` in whatever DB
  `DATABASE_URL` pointed at; a `.env` auto-loader made it hit the dev DB. History was lost (no backup), and test
  rows left the chain unverifiable. The owner approved a reset: the log was truncated and restarted with a
  `CHECKPOINT` entry ("dev audit log reset"); it verifies again. Phase 0.1 now guards tests to `*_test`
  databases only. **Never weaken that guard.**
- Bash heredocs in this environment mangle backslashes (`\b` became a backspace byte, `\n` became a newline
  inside Python strings). Write edit scripts with a file tool, or use exact-string edits.
- Corpus gate timings are load-sensitive; run gates alone, ideally from a frozen worktree.
- `git stash@{0}` / `stash@{1}` are the owner's old WIP — never pop or drop them.

---

## 7. Known open issues outside the in-flight task

- Owner-aware versions/cache: `version_registry UNIQUE(sha256, track)` makes two owners with the same file
  share one version and cached result — planned as Phase D (needs a migration).
- `unified_scoring` default and retiring the old scorer — Phase D, after a verdict-diff report.
- Not planned yet: role taxonomy (roles stay raw/UNMAPPED), job-description typed entries, language
  detection / deskew / rotation, seal-key rotation/KMS, persisting running jobs, integer position hashing,
  splitting `stages/s4_structure.py` (~2,600 lines), Phase E learned layout model (only if labelled accuracy
  plateaus below target), API authentication (owner said to leave it).

---

## 8. Prompts and documents produced in the planning sessions

- `RESOLUTION_PROMPT.md` (repo root, untracked) — the ADR-039 brief (done).
- Target architecture: `docs/architecture/EGCA_TARGET_ARCHITECTURE.md` + the Claude Doc linked above
  (the Doc is the current version and contains the full Phase 0 → D implementation prompt).
- Benchmarks: `docs/benchmarks/2026-11-30-phase0-baseline.md` (aggregates only).
