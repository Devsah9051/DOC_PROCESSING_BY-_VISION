"""Error framework for the EGCA validation gate.

Implements:
  * category heuristics  -> classify a raw failure message into a category
  * suspected-cause map   -> human/AI-actionable probable cause per category
  * severity policy       -> which categories block the gate

The machine-readable JSON schema lives in ``report.schema.json`` (section 3.2).
"""
from __future__ import annotations

import re

# Ordered: first matching pattern wins.
CATEGORY_HEURISTICS: list[tuple[str, str, str]] = [
    # (category, regex, suspected_cause)
    (
        "config",
        r"config\.yaml|Config parity|dead config|suspicious_score|"
        r"verifier_enabled|ocr_timeout|max_pdf_objects|weight keys?|rule IDs?",
        "Config key drift between config/config.yaml and app/config.py Config "
        "dataclass, or between weight keys and the RULES registry IDs. "
        "Reconcile the key/ID sets; remove or wire up dead keys.",
    ),
    (
        "credentials",
        r"DATABASE_URL|POSTGRES_PASSWORD|postgres:postgres|password mismatch|"
        r"creds? mismatch|authentication failed|password authentication",
        "Credential source mismatch (.env.example vs docker-compose.yml). "
        "Read creds from env/compose; make both files agree (never commit secrets).",
    ),
    (
        "schema",
        r"Phase1Output|pydantic|ValidationError|model_rebuild|OcrBox|word_id|"
        r"schema check|status vocabulary|VerdictStatus",
        "Pydantic schema drift. A model field was renamed/removed or a Literal "
        "vocabulary diverged from the spec (CLEAN/REVIEW/QUARANTINE).",
    ),
    (
        "contract",
        r"OpenAPI|openapi|contract|snapshot|endpoint|/phase1|/upload",
        "HTTP contract drift vs the committed OpenAPI snapshot. Re-baseline the "
        "snapshot only after confirming the API change is intentional.",
    ),
    (
        "lockfile",
        r"uv\.lock|lockfile|lock drift|pyproject|dependency",
        "uv.lock is out of sync with pyproject.toml. Run `uv lock` and commit it.",
    ),
    (
        "lint",
        r"ruff|E[0-9]{3}|F[0-9]{3}|eslint|prettier|no-unused|is not defined|"
        r"parsing error|Unexpected token",
        "Static-analysis violation. Fix the flagged file; do not suppress "
        "project-wide without a tracked waiver.",
    ),
    (
        "unit",
        r"pytest|assert|test_|FAILED|fixture|no_stress",
        "Unit test regression. Reproduce locally with `pytest tests/ -q`.",
    ),
    (
        "integration",
        r"docker|compose|init_db|append_only_log|PostgreSQL|connection refused|"
        r"could not translate host",
        "Integration environment failure (Postgres/compose). Ensure Docker is up "
        "and `scripts/init_db.py` ran before the full pytest pass.",
    ),
    (
        "build",
        r"tsc|vite build|TS[0-9]{4}|Could not resolve|Module not found|"
        r"Type .* is not assignable",
        "Frontend build failure (tsc/vite). Fix types/imports; build is fail-fast.",
    ),
    (
        "docs",
        r"DEBUGGING_REPORT|claims? (fix|resolved)|not in code|README",
        "Documentation claims a fix that is not present in code. Either implement "
        "the fix or correct the doc.",
    ),
    (
        "runtime",
        r"Traceback|Exception|ModuleNotFoundError|ImportError|SyntaxError",
        "Unexpected runtime/import error. Inspect the traceback; a new module or "
        "symbol is missing or misnamed.",
    ),
]

DEFAULT_CAUSE = (
    "Unclassified failure. Inspect the evidence and attach a category via "
    "CATEGORY_HEURISTICS in scripts/validate/error_framework.py."
)


def classify(message: str) -> tuple[str, str]:
    """Return (category, suspected_cause) for a raw failure message."""
    text = message or ""
    for category, pattern, cause in CATEGORY_HEURISTICS:
        if re.search(pattern, text, re.IGNORECASE):
            return category, cause
    return "runtime", DEFAULT_CAUSE


def enrich(issue: dict) -> dict:
    """Fill category/suspected_cause if missing, based on the message."""
    if not issue.get("category") or issue.get("category") in ("", "runtime"):
        category, cause = classify(issue.get("message", ""))
        issue.setdefault("category", category)
    if not issue.get("suspected_cause"):
        _, cause = classify(issue.get("message", ""))
        issue["suspected_cause"] = cause
    issue["severity"] = (issue.get("severity") or "MEDIUM").upper()
    return issue


def is_blocking(issue: dict) -> bool:
    return issue.get("severity") in {"CRITICAL", "HIGH"}


def rank_key(issue: dict):
    sev = issue.get("severity", "INFO")
    return (SEVERITY_RANK_LOCAL.get(sev, 9), issue.get("stage", ""), issue.get("id", ""))


SEVERITY_RANK_LOCAL = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}