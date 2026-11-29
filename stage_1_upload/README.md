# Stage 1: Intake

Validates uploaded files before any processing.

## Responsibilities
- Enforce max file size (10 MB default)
- Validate safe filename characters
- Magic-Byte Check: verify `%PDF-`, `PK` (DOCX), or valid UTF-8 text; reject spoofed extensions
- Encryption Check: reject password-protected/corrupt PDFs via pikepdf before YARA can see inside
- Zip-Bomb Guard: reject recursive/oversized DOCX archives & path traversal
- Compute SHA-256 of file bytes
- Check cache by `(sha256, pipeline_version, rules_version)`
- yara-python scan: detect embedded JS, auto-actions, VBA macros, DDE, external links
- Encrypted DOCX/ZIP: flag_bits & 0x1 on ZIP entries → BLOCKED (encrypted)
- CDR Reconstruction (conditional): only applied when YARA finds threats
  - Clean files → skip CDR, original bytes preserved, text layer intact
  - Medium findings → targeted sanitization
  - High findings → BLOCKED
- Open PDF with PyMuPDF; reject encrypted/corrupt documents
- Enforce max_pages (10) and max_pixels per page at 150 DPI
- Register version in version_registry (compare-and-swap)
- Non-PDF (DOCX/TXT): text extracted at intake, routed to REVIEW tier (synthetic provenance) — cannot pass Stage 2 visual verify

## Entry Point
`intake(file_bytes, filename, upload_id, cfg, job=None)` → `IntakeContext` (includes `sanitized_artifact` and `scan_findings`)

- `scan_enabled` gating (default `false`): when `false`, no YARA/CDR scan runs; original bytes pass through as `SanitizedArtifact` with `raw_sha256` set for audit provenance
- When `scan_enabled=True`, synchronous 4-stage scan (magic-byte → zip-bomb → yara → CDR) runs before version registration
- `/OpenAction` informational only: YARA maps `/OpenAction` to Informational severity; stripped by CDR for Medium findings, never blocks on its own
- Encrypted DOCX/ZIP entries (flag_bits & 0x1) → outcome `BLOCKED`, reason `encrypted`
- Non-PDF files → `file_type` set to `docx`/`text`; pipeline routes to `REVIEW` (not hardcoded CLEAN) since Stage 2 visual witness requires a pymupdf document

## Outcomes
- **READY** — passed all checks; `cdr_applied=False` means text layer intact for fast path
- **DUPLICATE** — cache hit, previously processed
- **REJECTED** — unsafe filename, oversized, unsupported type, corrupt/encrypted PDF, too many pages
- **BLOCKED** — zip bomb, suspicious PDF object, YARA High threat detected, scan infection, encrypted DOCX/ZIP
- **FAILED** — version registration error
- **EXPIRED** — version registration failed
- **REVIEW** — non-PDF file with synthetic provenance (cannot be visually verified by Stage 2)

## Spec Coverage
See `checkpoints/stage1_intake.md` for full spec gap analysis.
