# Corpus gate — Phase 0 baseline (af7047d + Phase 0; column_gutter_detection off)

Date: 2026-11-30 · 66 local PDFs (never committed; aggregates only)

| Metric | Value |
|---|---|
| verdicts | {"CLEAN": 37, "QUARANTINE": 24, "REVIEW": 5} |
| stage1 | {"READY": 65, "BLOCKED": 1} |
| stage2_s_per_page | {"median": 8.19, "p95": 13.02} |
| text_docs | 42 |
| name_found_pct | 59.5 |
| email_found_pct | 97.6 |
| phone_found_pct | 88.1 |
| spurious_sections_median | 3.0 |
| spurious_sections_mean | 4.05 |
| dup_canonical_docs_pct | 71.4 |
| experience_section_docs | 36 |
| experience_entries_docs_pct | 52.8 |
| entries_total | 51 |
| entries_complete_pct | 45.1 |
| sections_per_label | {"awards": 1, "certifications": 9, "contact": 42, "education": 38, "experience": 36, "projects": 18, "skills": 35, "summary": 19} |

Rules (documents in which each rule fired):

| Rule | Docs |
|---|---|
| UNCORROBORATED_TEXT_MISMATCH | 28 |
| UNCORROBORATED_NOT_VISIBLE | 14 |
| NOT_VISIBLE | 14 |
| GARBLED | 10 |
| IMAGE_HEAVY_SCAN | 8 |
| PRIVATE_USE | 7 |
| LOW_CONTRAST | 3 |
| TINY_FONT | 3 |
| FONT_ANOMALY | 2 |
| TEXT_SOURCE | 2 |
| ZERO_WIDTH_CHAR | 2 |
| SCAN_INFECTED | 1 |
| INVISIBLE_OPACITY | 1 |
| COVERED_BY_SHAPE_INFO | 1 |
| OFF_PAGE | 1 |

## Labelled synthetic set (tests/fixtures/eval)

| Field | Precision | Recall |
|---|---|---|
| name | 1.0 | 1.0 |
| email | 1.0 | 1.0 |
| phone | 1.0 | 1.0 |
| sections | 1.0 | 0.9 |
| section_bounds | 1.0 | 0.85 |
| subsections | 0.0 | 0.0 |
| entry_org | 1.0 | 0.861 |
| entry_role | 1.0 | 0.806 |
| entry_start | 1.0 | 0.861 |
| entry_end | 1.0 | 0.861 |
