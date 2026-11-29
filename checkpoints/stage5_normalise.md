# Stage 5: Normalise — Checkpoint Log

## Overview
**File:** `stages/s5_normalise.py`
**Pipeline Role:** Token normalisation — taxonomy-based skill canonicalisation, output building, report_hash computation, Ed25519 sealing, cache writing.
**Dependents:** `app/pipeline.py` Stage 5 block; `config/taxonomy.yaml`; `app/seal.py:seal_fields()`; `app/db.py:cache_insert()`.

---

## Purpose
- Load taxonomy from `config/taxonomy.yaml`
- Normalise tokens to canonical skills using exact match + rapidfuzz fuzzy matching (threshold from config.fuzzy_threshold)
- Negative pairs blocklist (Java≠JavaScript, C≠C#)
- Provenance tags: STATED, NORMALIZED, INFERRED
- Status: PRESENT, UNMAPPED
- Skill relations from taxonomy `related` field
- Value normaliser: units (years, months, percent, usd, date) — JD track behind normalise_jd_enabled
- Invariants: one canonical per token, unmapped rate tracked
- Build `Phase1Output` with sections, tokens, verdict, versions, timings, prev_hash
- Compute `report_hash` (stage5_root) = SHA-256 of canonical JSON (excluding report_hash, signature, timings_ms) — includes ALL Stage 5 fields
- Compute `signature` = Ed25519 sign of stage5_root + file_state_hash + versions
- Write output to DB cache via `cache_insert()`

---

## Current State

### Key Functions
- `load_taxonomy()` — loads `config/taxonomy.yaml` skills dict
- `_canonicalize(text, taxonomy, fuzzy_threshold)` — exact match → rapidfuzz fallback (threshold from config)
- `normalise_tokens(tokens, taxonomy, track, neg_pairs)` — deduplicate by canonical skill, aggregate word_ids, add provenance/status/relations/value
- `_normalise_value(text)` — extract numeric value + unit
- `build_output(...)` — builds `Phase1Output`, computes hash + signature; accepts normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants
- `compute_report_hash(...)` — deterministic hash excluding timings_ms; includes all Stage 5 normalisation fields
- `write_cache(sha256, output)` — inserts into `resume_cache` table

---

## Applied Patches (additional)

| # | Change | Location | Reason |
|---|--------|----------|--------|
| 4 | Negative pairs blocklist | `stages/s5_normalise.py`, `config/config.yaml` | Java≠JavaScript, C≠C# |
| 5 | Provenance tags | `stages/s5_normalise.py` | STATED/NORMALIZED/INFERRED per token |
| 6 | Status field | `stages/s5_normalise.py` | PRESENT/UNMAPPED per token |
| 7 | Skill relations | `stages/s5_normalise.py` | From taxonomy `related` field |
| 8 | Value normaliser | `stages/s5_normalise.py` | Units: years, months, percent, usd, date |
| 9 | Invariants + unmapped_rate | `stages/s5_normalise.py` | One canonical per token, unmapped rate tracked |
| 10 | fuzzy_threshold from config | `stages/s5_normalise.py` | Replaced hardcoded 85 with config.fuzzy_threshold |
| 11 | taxonomy_version | `stages/s5_normalise.py`, `app/schemas.py` | Recorded in Phase1Output |
| 12 | JD track gate | `stages/s5_normalise.py` | normalise_jd_enabled=false default |
| 13 | Stage 5 fields in report_hash | `stages/s5_normalise.py` | normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants |

## Configuration Dependencies (`config/config.yaml`)
| Key | Default | Used In Stage 5 |
|-----|---------|-----------------|
| `pipeline_version` | "1.0.0" | versions dict in output |
| `rules_version` | "1.0.0" | versions dict in output |
| `fuzzy_threshold` | 85 | `_canonicalize()` threshold |
| `normalise_jd_enabled` | false | JD track value normalisation |
| `negative_pairs` | [java,javascript],[c,csharp] | Negative pair blocklist |
| `verifier_enabled` | false | Independent verifier gate (L1-L3 per upload when on) |
| `structure_content_tree_enabled` | true | §8.9 content tree extraction; frontend ContentTree view implemented |

### `config/taxonomy.yaml`
10 skills with aliases and related terms: python, java, javascript, typescript, sql, aws, docker, kubernetes, machine_learning, project_management

---

## Test Coverage
**File:** `tests/test_s5_normalise.py`
| Test | Function | Status |
|------|----------|--------|
| `test_normalise_canonical_skills` | normalise_tokens() canonical + dedup | PASS |
| `test_normalise_unknown_skill_kept` | normalise_tokens() unknown skill passthrough | PASS |
| `test_build_output_hash_and_seal` | build_output() hash stability + signature | PASS |
| `test_structure_field_changes_report_hash` | Changing structure field changes report_hash | PASS |
| `test_negative_pair_java_javascript_blocked` | Java/JavaScript negative pair | PASS |
| `test_negative_pair_c_csharp_blocked` | C/C# negative pair | PASS |
| `test_provenance_tags` | STATED/NORMALIZED/INFERRED per token | PASS |
| `test_status_present_unmapped` | PRESENT/UNMAPPED status | PASS |
| `test_skill_relations_from_taxonomy` | Related skills from taxonomy | PASS |
| `test_unmapped_rate_tracked` | Unmapped rate computation | PASS |
| `test_value_normaliser_units` | Value normaliser extracts units | PASS |
| `test_fuzzy_threshold_from_config` | fuzzy_threshold from config not hardcoded | PASS |
| `test_build_output_stage5_fields_change_hash` | Stage 5 fields change report_hash | PASS |

## Known Issues & Remaining Tasks

| Issue | Severity | Details | Fix Needed |
|-------|----------|---------|------------|
| (none) | — | All Section 9 core features implemented | — |

### Spec Gaps (Section 9) — MOSTLY RESOLVED
| Spec Ref | Requirement | Current State | Gap |
|----------|-------------|---------------|-----|
| 9.2 | Term normaliser: exact match, then alias match | Complete | Negative pairs added |
| 9.2 | Value normaliser: standard units | Complete | — |
| 9.2 | Provenance tags: STATED, NORMALIZED... | Complete | — |
| 9.2 | Status: PRESENT, UNMAPPED... | Complete | — |
| 9.3 | Skill relations | Complete | — |
| 9.4 | Invariants | Complete | — |
| 9.5 | Output: normalised record, relations, provenance | Complete | — |
| 9.7 | Taxonomy source: ESCO/O*NET bases | Partial (10 skills) | Expand taxonomy |
| 8.9 | Content tree extraction | Complete backend-side (`structure_content_tree_enabled`); `StructureResult.content_tree` + `Phase1Output.structure_content_tree` wired | Frontend ContentTree view implemented (ADR-036) |

---

## Next Steps
1. Expand taxonomy from public bases per Section 9.7
2. Move to Phase 3 verifier integration

---

## Relevant File Links
- `stages/s5_normalise.py` — Stage 5 implementation
- `config/taxonomy.yaml` — skills taxonomy
- `app/seal.py` — seal_fields()
- `app/db.py` — cache_insert()
- `app/pipeline.py` — calls Stage 5 functions
- `tests/test_s5_normalise.py` — unit tests (13 tests)

---

## Checkpoint Status
**Status:** OPERATIONAL — spec Section 9 core features implemented
**Last Verified:** 2026-11-29 — All 13 Stage 5 tests pass; 296 total tests (383 passed, 0 skipped with a reachable DB)
**Next Review:** When taxonomy is expanded or verifier integration needed