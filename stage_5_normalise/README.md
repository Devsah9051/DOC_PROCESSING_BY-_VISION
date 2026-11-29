# Stage 5: Normalise

Token normalisation — taxonomy-based skill canonicalisation, output building, sealing, cache write.

## Responsibilities
- Load taxonomy from `config/taxonomy.yaml`
- Pick skill candidates from the skills section / content tree (plus experience/project technologies); fallback = exact dictionary hits among clean words (`skill_candidates()`)
- Normalise candidates to canonical skills (exact match → rapidfuzz fuzzy ≥ config.fuzzy_threshold, default 85); negative pairs only block FUZZY merges, never a STATED skill
- Build `Phase1Output` with sections, tokens, verdict, versions, timings, prev_hash
- Compute `report_hash` (stage5_root) excluding `timings_ms`, including all structure fields, clean_artifact_sha256, raw_sha256, sanitized_sha256, normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants, structure_content_tree
- The content tree is attested twice: inside Stage 4's `structure_record_root` (record_payload["content_tree"]) and directly as `structure_content_tree` in `report_hash` (when `structure_content_tree_enabled`)
- `Phase1Output.normalised_tokens` carries the canonical skills (sealed); `invariants` / `unmapped_rate` are lifted to top-level fields
- Compute `signature` = Ed25519 sign of stage5_root + file_state_hash + versions
- Write output to DB cache via `cache_insert()`

## Key Functions
- `load_taxonomy()` — loads skills dict
- `normalise_tokens(tokens, taxonomy, track, neg_pairs)` — deduplicate by canonical skill; adds provenance (STATED/NORMALIZED/INFERRED), status (PRESENT/UNMAPPED), relations, value
- `build_output(...)` — builds Phase1Output with hash + signature; accepts structure_result, clean_artifact_sha256, raw_sha256, sanitized_sha256, normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants, structure_content_tree
- `compute_report_hash(...)` — deterministic hash computation including structure fields + clean_artifact_sha256 + raw_sha256 + sanitized_sha256 + all Stage 5 normalisation fields
- `write_cache(sha256, output)` — inserts into resume_cache keyed by the real `parser_build_id` (same value the cache lookup uses)

## Spec Coverage
See `checkpoints/stage5_normalise.md` for full spec gap analysis.
