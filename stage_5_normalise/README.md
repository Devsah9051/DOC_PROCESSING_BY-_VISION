# Stage 5: Normalise

Token normalisation — taxonomy-based skill canonicalisation, output building, sealing, cache write.

## Responsibilities
- Load taxonomy from `config/taxonomy.yaml`
- Normalise tokens to canonical skills (exact match → rapidfuzz fuzzy ≥ config.fuzzy_threshold, default 85)
- Build `Phase1Output` with sections, tokens, verdict, versions, timings, prev_hash
- Compute `report_hash` (stage5_root) excluding `timings_ms`, including all structure fields, clean_artifact_sha256, raw_sha256, sanitized_sha256, normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants, structure_content_tree
- Compute `signature` = Ed25519 sign of stage5_root + file_state_hash + versions
- Write output to DB cache via `cache_insert()`

## Key Functions
- `load_taxonomy()` — loads skills dict
- `normalise_tokens(tokens, taxonomy, track, neg_pairs)` — deduplicate by canonical skill; adds provenance (STATED/NORMALIZED/INFERRED), status (PRESENT/UNMAPPED), relations, value
- `build_output(...)` — builds Phase1Output with hash + signature; accepts structure_result, clean_artifact_sha256, raw_sha256, sanitized_sha256, normalised_tokens, taxonomy_version, negative_pairs_applied, unmapped_rate, invariants, structure_content_tree
- `compute_report_hash(...)` — deterministic hash computation including structure fields + clean_artifact_sha256 + raw_sha256 + sanitized_sha256 + all Stage 5 normalisation fields
- `write_cache(sha256, output)` — inserts into resume_cache

## Spec Coverage
See `checkpoints/stage5_normalise.md` for full spec gap analysis.
