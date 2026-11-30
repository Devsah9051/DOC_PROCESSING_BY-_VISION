# EGCA Git-Pull Validation & Compatibility Gate

Deterministic, offline-friendly validation that runs after every pull / on CI.
It **never modifies application logic** (`app/`, `stages/`) — it only inspects,
tests, and reports. The gate exits `0` only when every stage passes; otherwise
it exits `1` and prints a ranked report (CRITICAL → LOW).

## Lifecycle

```mermaid
flowchart TD
    A[Preflight] --> B[Lint]
    B --> C[Unit]
    C --> D[Integration]
    D --> E[Build]
    E --> F[Compat]
    F --> G[Report]
    G -->|all pass| H[exit 0]
    G -->|any fail / blocking| I[exit 1 + ranked report]

    classDef collect fill:#e8f0fe,stroke:#3367d6;
    classDef fast fill:#fce8e6,stroke:#c5221f;
    class B,C,D,F collect;
    class E fast;
```

* **Collect-all** (fail-fast OFF): Lint, Unit, Integration, Compat — every issue is gathered.
* **Fail-fast ON**: Build — stops at the first `tsc`/`vite` error.

## Stages

| # | Stage       | Weight | Fail-fast | Tool / Command                                   | Artifact            |
|---|-------------|--------|-----------|--------------------------------------------------|---------------------|
| 1 | Preflight   | 5      | abort     | `preflight.py` (files, py≥3.11, uv, tools)       | —                   |
| 2 | Lint        | 15     | OFF       | `ruff check .` + `npm run lint` (eslint)         | —                   |
| 3 | Unit        | 25     | OFF       | `pytest tests/ -q` (PYTHONPATH=.)                | `junit.xml`         |
| 4 | Integration | 20     | OFF       | compose up → `init_db.py` → full `pytest`        | `junit.xml`         |
| 5 | Build       | 15     | **ON**    | `npm install` → `npm run build` (tsc && vite)    | —                   |
| 6 | Compat      | 20     | OFF       | `check_contracts.py` (10 contract checks)        | `compat-diff.json`  |
| 7 | Report      | —      | —         | `report.py` (aggregate, rank, exit code)         | `validation-report.json` |

Each stage prints a machine line `STAGE <name> <pct>%` and appends to the GitHub
step summary. Artifacts are written to `.validate/artifacts/`.

## Gate policy

* **Exit 0** ⇔ every executed stage is `PASS` **and** there are no `CRITICAL`/`HIGH` issues.
* **Exit 1** otherwise, with issues ranked `CRITICAL → HIGH → MEDIUM → LOW → INFO`.
* `SKIP` (tool absent, e.g. no Docker/Node locally) is **non-blocking** and excluded
  from the weighted average; the stage is listed as `SKIP` in the report.
* Overall % = weight-renormalised average of executed stages.
* Credentials are read from env / compose only — no secrets are committed.

## Error framework (section 3.2)

Report schema: [`scripts/validate/report.schema.json`](scripts/validate/report.schema.json).
Issue object:

```json
{ "id": "COMPAT-CR-001", "stage": "compat", "category": "credentials",
  "severity": "CRITICAL", "message": "...", "suspected_cause": "...",
  "evidence": "...", "file": ".env.example", "line": null }
```

### Category heuristics (first match wins)

| Category     | Matches (regex, case-insensitive)                                   | Suspected cause |
|--------------|---------------------------------------------------------------------|-----------------|
| config       | `config.yaml`, parity, dead config, weight keys, rule IDs           | Key/ID drift between YAML, `Config`, and `RULES` |
| credentials  | `DATABASE_URL`, `POSTGRES_PASSWORD`, `postgres:postgres`, auth fail | `.env.example` vs compose mismatch |
| schema       | `Phase1Output`, pydantic, `OcrBox`, `word_id`, status vocabulary    | Model field renamed/removed; vocabulary drift |
| contract     | `OpenAPI`, snapshot, `/phase1`, `/upload`                           | HTTP contract drift vs snapshot |
| lockfile     | `uv.lock`, lock drift, pyproject                                    | `uv lock` not re-run |
| lint         | `ruff`, `E/F####`, `eslint`, `no-unused`                            | Static-analysis violation |
| unit         | `pytest`, `assert`, `FAILED`, fixture                               | Unit regression |
| integration  | `docker`, `compose`, `init_db`, `PostgreSQL`                        | Postgres/compose env failure |
| build        | `tsc`, `vite build`, `TS####`, `Could not resolve`                  | Frontend type/import error |
| docs         | `DEBUGGING_REPORT`, claims fix, not in code                         | Doc claims a fix absent from code |
| runtime      | `Traceback`, `Exception`, `ModuleNotFoundError`                     | Missing/misnamed symbol |

Full mapping lives in [`scripts/validate/error_framework.py`](scripts/validate/error_framework.py).

## Landmine coverage

| Landmine                                                        | Check                    | Current status |
|-----------------------------------------------------------------|--------------------------|----------------|
| `OcrBox` missing `word_id` (breaks Stage4/5 OCR-only)           | `COMPAT-SC-002`          | present (pass) |
| Stage5 `skills` not passed to `build_output`                    | unit `test_s5_normalise` | passed (pass)  |
| Dead config keys (`ocr_timeout`, `verifier_enabled`, …)         | `COMPAT-CFG-003`         | flagged (LOW)  |
| Weight keys ≠ rule IDs                                          | `COMPAT-W-001`           | flagged (HIGH) |
| `DEBUGGING_REPORT` claims not in code                           | `COMPAT-DR-001`          | scan (LOW)     |
| `.env.example` vs compose credential mismatch                   | `COMPAT-CR-001`          | flagged (CRIT) |

## Run locally

```powershell
# Full gate (uses Docker + Node when available; SKIPs otherwise)
.\validate.ps1

# Fast gate — no Docker/Node required (skips Integration + Build)
.\validate.ps1 -Fast

# Or via Python / Make
python scripts\validate\run_all.py --fast
make validate-fast
```

Expected `STAGE` sequence (full, all tools present, healthy repo):

```
STAGE preflight 100%
STAGE lint 100%
STAGE unit 100%
STAGE integration 100%
STAGE build 100%
STAGE compat 100%
STAGE report 100%
```

On the current tree the Compat stage legitimately reports the landmines above, so
`compat` is `< 100%` and the gate exits `1` with a ranked report — this is the gate
working as designed.

## CI

`.github/workflows/validate.yml` runs on push / PR / manual dispatch. It uses two
composite actions: `setup` (uv + Node + caches) and `validate-stage` (runs one stage
and mirrors output to the step summary). Lint/Unit/Integration/Compat use
`continue-on-error` to collect all issues; Build is fail-fast; Report runs with
`if: always()` and uploads `validation-artifacts`.