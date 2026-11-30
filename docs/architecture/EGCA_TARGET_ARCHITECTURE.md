# EGCA Phase 1 — Target Architecture (final, for implementation)

Date: 2026-11-30 · Baseline: HEAD `af7047d` (pipeline_version 1.2.0, 394 tests)
Status: design approved for implementation. Every "measured" number below was produced on the local
66-PDF corpus (`testinggggggg/`, never committed) with the database stubbed. Targets are acceptance criteria.

---

## 1. Measured baseline (what is actually slow or wrong today)

| Area | Measured today | Root cause |
|---|---|---|
| End-to-end time, 1-page born-digital PDF | 6–9 s (16 s if the OCR model is not pre-loaded) | Stage 2 is 99% of the time |
| Stage 2 breakdown (warm model) | ~7 s: OCR 5.6–6.2 s (85%), everything else ≤ 1.3 s | Full-page OCR on every document (`ocr_audit_min_one_page`) |
| OCR cost split | text detection 0.3 s/page; recognition ~70 ms **per line** (5–7.5 s/page) | Recognition scales with lines; DPI 100 vs 150 makes no difference |
| Stages 1, 3, 4, 5 | 0.02–0.09 s each | — (not a bottleneck) |
| Stage 1 hostile inputs | empty / 1-byte file → READY; `.pdf` containing plain text → READY; PDF named `.exe` → READY; filename `../../etc/passwd.pdf` kept verbatim; ZIP-not-DOCX → BLOCKED (should be REJECTED); DOCX `../` entry → reason `archive_bomb` (wrong); UTF-16 text → REJECTED | No empty check, no extension allowlist, no extension↔content check, filename not reduced to a basename, outcome categories mixed |
| Stage 1 correct today | encrypted, >max_pages, >max_bytes, truncated, polyglot, NUL in name, zip bomb, VBA, JS in object streams | (keep) |
| DOCX/TXT | strong injection in TXT → REVIEW only (PDF → QUARANTINE); DOCX hidden/white/tiny runs reach clean text | Non-PDF branch skips the injection scan; DOCX CDR keeps every `w:t` |
| Quarantine false positives (21 of 66 PDFs) | 7 docs: only 4–6 icon-font glyphs (FontAwesome/tabler-icons/Socicon) → PRIVATE_USE+GARBLED; ~10 docs: 1–5 thin glyphs (`–` `·` `.`) or one word → NOT_VISIBLE | Icon glyphs scored as attacks; ghost-diff on thin glyphs; one invisible word quarantines a document |
| Empty extraction | 8 image-only scans → CLEAN with no content when OCR returns nothing | No "no extractable text" outcome |
| Sections (35 docs with text) | gutter off / on: name found 19 / 28; spurious sections per doc (median) 5 / 2; docs with ≥3 spurious 25 / 12; duplicate canonical sections 28 / 27; experience entries extracted 14 / 18 (experience section present 32 / 27) | Wrapped headings split; letter-spaced headings (`d ’ i n t`); surnames/sub-headings treated as sections; no heading levels (sub-sections become duplicates); entry segmentation weak |

---

## 2. Design principles

1. **Layout ≠ semantics.** Geometry (lines, columns, blocks, reading order) is computed first and never depends
   on section names; semantic classification runs on the finished blocks.
2. **Evidence is tiered by cost.** Cheap witnesses run on everything; expensive OCR recognition runs only where a
   cheaper witness raises doubt, plus a keyed random sample. Evidence integrity is preserved: every word still
   needs a witness, and every negative finding needs confirmation.
3. **Glyphs are not text.** Icons, bullets and dashes are classified once (ICON_GLYPH) and excluded from both
   text and attack scoring.
4. **One outcome vocabulary.** REJECTED = malformed / unsupported / policy (not hostile). BLOCKED = hostile.
   READY = proceeds. REVIEW / QUARANTINE / CLEAN are verdicts after verification.
5. **Deterministic and sealed.** Everything that changes output is versioned (pipeline_version 1.3.0) and
   attested; legacy rows keep verifying.

---

## 3. Target pipeline

```
Upload (stream, size cap)
  └─ Stage 1 Intake ─ C1 input · C2 validation ─────────────────────────── REJECTED | BLOCKED | READY
       └─ Stage 3 pre-gate (version / job / cache)
            └─ Stage 2 Verify ─ C3 render · C4-C7 witness tiers ────────── words + findings + clean_text
                 └─ Stage 3 post-gate (single scorer, never downgrade) ─── CLEAN | REVIEW | QUARANTINE
                      └─ Stage 4 Structure ─ C8 reading order · C9 layout blocks · C10 sections/tree
                           └─ Stage 5 Normalise + Seal ─ C11 output · C12 schema validation
```
Checkpoints C1–C12 map onto the existing `timings_ms` + per-stage SSE events; each records status, start,
duration and an actionable error code.

---

## 4. Stage 1 — Intake (checks in this exact order; first failure wins)

| # | Check | Outcome on failure |
|---|---|---|
| 1 | Streamed size cap (`max_bytes`) before buffering (exists, ADR-039) | REJECTED `file_exceeds_max_bytes` (HTTP 413) |
| 2 | **Empty / too small** (< 32 bytes or no non-whitespace content) | REJECTED `empty_file` |
| 3 | **Filename**: reduce to basename (strip `/`, `\`, drive, `..`), NFC, remove control chars, max 200 chars; keep original only in the audit payload | REJECTED `unsafe_filename` only if nothing remains |
| 4 | **Extension allowlist**: `.pdf .docx .txt` (config) | REJECTED `unsupported_extension` |
| 5 | Magic-byte sniff (exists) + **extension ↔ content consistency** (`.pdf` must be PDF, `.docx` must be OOXML, `.txt` must be text) | REJECTED `type_mismatch` (record both) |
| 6 | Type-specific structure: PDF opens, page count, encryption (exist); DOCX: valid ZIP, required parts, entry count, ratio, **`../` → BLOCKED `zip_path_traversal`** (correct reason), **missing document.xml → REJECTED** (not BLOCKED); TXT: BOM detection (UTF-8/UTF-16 LE/BE), binary-ratio check | REJECTED / BLOCKED as listed |
| 7 | Hybrid scanner: raw + YARA on decompressed object dictionaries + structural (exists, ADR-039) | BLOCKED on confirmed High |
| 8 | CDR: targeted only; **failure keeps original + Medium `CDR_FAILED` → REVIEW**, never rasterise | — |
| 9 | Version register **owner-aware** (see §9, needs migration) | — |

Budget: < 100 ms per file (measured today: 0–30 ms).

---

## 5. Stage 2 — Verify: tiered witness

| Tier | What | Runs on | Cost (measured) |
|---|---|---|---|
| W0 | Text layer + typography + cheap rules; drawings/texttrace cached once per page (exists) | every page | ≤ 0.9 s/page |
| W1 | Render witness: ghost-diff (erase text layer, residual ink) + contrast (exists) | every page | ~0.3 s/page |
| **W2 (new)** | **Text detection only** (PP-OCRv5 mobile det): every text-layer line must overlap a detected text box | every page | **0.3 s/page** |
| **W3 (new)** | **Targeted recognition** of line crops (PP-OCRv5 mobile rec, batched) for: (a) lines with any W0/W1 flag, (b) lines with no W2 box, (c) words W1 claims are NOT_VISIBLE, (d) a keyed sample of K lines/page (default K = 8, `sha256`-keyed, deterministic) | selected lines only | ~70 ms/line → **~0.6–1 s/page** |
| W4 | Full OCR (det + rec) | pages with no/insufficient text layer, erase failure | as today (~6 s/page) |
| Second look | Re-OCR tight crops of lines W4 missed (exists) | W4 pages | small |

Rules that change:
- **ICON_GLYPH unification:** a word whose font matches the icon-font pattern, or whose text is only
  private-use / bullet / dash characters, is ICON_GLYPH (Informational, weight 0). PRIVATE_USE, GARBLED and
  NOT_VISIBLE never fire on ICON_GLYPH words. (Removes the 7 icon-font quarantines.)
- **NOT_VISIBLE needs confirmation:** W1 "not visible" becomes a finding only if W3 recognition of that crop does
  **not** read the word (fuzzy < threshold). Words W3 reads are visible (W1 false positive). Glyph-only words
  never produce NOT_VISIBLE. (Removes the thin-glyph quarantines; real white/opacity text still fails W3.)
- **No-text outcome:** a page whose final clean text is empty after W4 → `NO_EXTRACTABLE_TEXT` (Medium) →
  REVIEW; a document with no clean text is never CLEAN.
- **OCR failures recorded:** `OCR_UNAVAILABLE` (Informational) for every attempted-and-failed tier.
- `ocr_audit_min_one_page` is retired in favour of W2 + W3 (both always on, cheap). Keep the flag for one
  release as a fallback.

Budget: born-digital ≤ 1.5 s/page (from ~7 s); scanned pages unchanged (they genuinely need W4).

**OCR engine decision:** keep PaddleOCR 3.x with PP-OCRv5 *mobile* det/rec (already configured; models cached).
The cost is recognition per line, so the win comes from recognising fewer lines, not from a different engine.

| Option | Verdict |
|---|---|
| Tesseract | No binary installed; weaker on designed two-column CVs; new system dependency → no |
| RapidOCR (ONNX) | Same PP-OCR models on onnxruntime (installed); similar per-line cost; new package → not needed now |
| EasyOCR / docTR | Torch-based, heavier → no |
| PP-OCRv5 server / v6 medium | More accurate, slower → only as an optional W4 setting for scans |

---

## 6. Stage 3 — Govern
- Single scorer: `unified_scoring` becomes the default **after** a corpus comparison shows the verdict changes;
  then the old severity-weight path is retired. Thresholds unchanged (ADR-015). Never downgrade a Stage 2
  QUARANTINE (unchanged).
- Non-PDF branch: same injection scan and `compute_verdict` as PDF (TODAY_FIX item 4).

---

## 7. Stage 4 — Structure (layout first, semantics second)

### 4a Layout (geometry only)
1. **Letter-spacing merge (new):** runs of single-character words on one baseline with near-uniform gaps
   (≤ 1.5× char width, same font/size) are merged into one word before line building
   (fixes `D I P L O M E S`, `d ’ i n t`).
2. Lines: font-height-relative y-bands (exists).
3. Columns: whitespace-gutter XY-cut — **`column_gutter_detection` ON by default** (measured better on names,
   spurious sections, entries) once the experience-section regression (32 → 27) is fixed by item 5 below.
4. **Blocks (new, sealed):** lines grouped into blocks by vertical gap (> 1.2× line pitch), indent change,
   font/style change, or column boundary. Block = {block_id, page, bbox, line_ids, word_ids, style, reading_order}.
5. Reading order: columns left→right, blocks top→bottom within a column; full-width blocks (header/name band)
   first.

### 4b Heading detection (style-based, document-specific)
1. Collect line styles (size bucket, bold, caps, colour). The **heading style** is the most frequent style used
   by short (≤ 6 words), non-sentence lines that start a block, excluding body style.
2. Levels: style rank by size/bold → level 1 (section) and level 2 (sub-section). Alias matches confirm a style;
   a style is never inferred from one line.
3. **Wrapped headings:** consecutive heading-style lines with gap < 0.6× pitch are one heading.
4. **Name band:** the largest-font line(s) in the top band of page 1 → `personal.name`, never a section.

### 4c Section classification (semantic)
- Canonical label from the alias dictionary (EN + FR), then contains/fuzzy on the joined heading text; unknown →
  `other` with the original heading kept (`detection_method`, `confidence`).
- **Sub-sections, not duplicates:** a level-2 heading, or a repeated canonical label directly under the same
  level-1, becomes a child of that section (e.g. Compétences → techniques / transversales).

### 4d Content tree
Document → Section (level 1) → Sub-section (level 2) → Entry → Fields. Entry boundaries = block boundaries +
date anchors + entry-header style (bold/size line followed by a date or org line). Per-field STATED/DERIVED
provenance, completeness, spans, confidence (all exist from ADR-040) are kept.

### Output levels (sealed)
- Page: page, size, hash of page text, status.
- Block: block_id, page, type (heading | body | list | glyph | furniture), text, bbox, reading_order, source, word_ids.
- Section: section_id, original heading, canonical label, level, parent_id, page range, ordered block_ids,
  detection_method, confidence, validation status.

Raw OCR, corroborated words, blocks and sections stay separate; nothing is fabricated or overwritten.

---

## 8. Stage 5 — Normalise + Seal
Unchanged in shape: skills from the tree; roles raw/UNMAPPED until a role taxonomy exists; taxonomy_version
independent (exists). New sealed fields are hashed only when present; pipeline_version **1.3.0**.

---

## 9. Cross-cutting
- **Test DB guard** (TODAY_FIX item 1) before any further test work.
- **Config:** `Config()` == `config.yaml` for every key (test).
- **Owner-aware versions/cache (migration):** replace the `UNIQUE(sha256, track)` constraint use with
  owner-aware lookup; cache key adds owner (or re-stamps as_of on hit). Needs `scripts/migrations/003_*.sql`.
- **Dependencies:** declare pikepdf, yara-python, defusedxml (TODAY_FIX item 2).

---

## 10. Implementation order and acceptance (re-measure on the corpus after each)

| Phase | Scope | Acceptance |
|---|---|---|
| A (today) | TODAY_FIX_PROMPT items 1–16 + Stage 1 checks §4 (#2–#6) + ICON_GLYPH unification + no-text REVIEW | Hostile-input table all correct; DOCX/TXT injection → QUARANTINE; quarantines on corpus ≤ 8/66 |
| B | Stage 2 W2 + W3 + NOT_VISIBLE confirmation; retire full-page audit OCR | Born-digital Stage 2 ≤ 1.5 s/page; quarantines ≤ 3/66 (real attacks only); no evidence tier removed |
| C | Stage 4 letter-spacing merge, blocks, style-based headings with levels, sub-sections, name band; gutter ON | On the 35+ text docs: name ≥ 90%, spurious sections median ≤ 1, duplicate canonical sections ≤ 15%, experience entries in ≥ 85% of docs with an experience section |
| D | Owner-aware version/cache migration; unified scorer default | Two owners never share a version or cached output; verdict diff report reviewed |

Each phase: additive, flag-gated where it changes verdicts, tests per item, docs + ADR, pipeline_version bump
when sealed output changes, push without force.
