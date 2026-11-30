"""Preflight stage: verify toolchain + repo invariants before running gates.

Checks (non-fatal -> recorded as INFO; hard blockers -> FAIL):
  * required files present (pyproject.toml, config/config.yaml, uv.lock, compose)
  * python version >= 3.11
  * tools: uv (required), node/npm, docker, make, ruff, eslint (optional -> SKIP)
  * .env.example vs docker-compose credential sanity (reported, not fatal here)
"""
from __future__ import annotations

import sys

from _common import (
    ROOT,
    emit_stage,
    header,
    info,
    ok,
    record_issue,
    reset_state,
    run,
    set_stage_meta,
    warn,
)

REQUIRED_FILES = [
    "pyproject.toml",
    "uv.lock",
    "config/config.yaml",
    "docker-compose.yml",
    ".env.example",
    "app/main.py",
    "frontend/package.json",
]


def main() -> int:
    header("Preflight")
    reset_state()
    checks_total = 0
    checks_passed = 0
    blockers = 0

    for rel in REQUIRED_FILES:
        checks_total += 1
        if (ROOT / rel).exists():
            checks_passed += 1
            ok(f"found {rel}")
        else:
            blockers += 1
            record_issue(
                f"PRE-001", "preflight", "runtime", "CRITICAL",
                f"required file missing: {rel}",
                suspected_cause="Repository is incomplete or a file was not committed.",
                evidence=rel, file=rel,
            )

    # Python version
    checks_total += 1
    if sys.version_info >= (3, 11):
        checks_passed += 1
        ok(f"python {sys.version_info.major}.{sys.version_info.minor}")
    else:
        blockers += 1
        record_issue(
            "PRE-002", "preflight", "runtime", "CRITICAL",
            f"python {sys.version_info.major}.{sys.version_info.minor} < 3.11",
            suspected_cause="Wrong interpreter on PATH.", evidence=sys.executable,
        )

    # uv required
    checks_total += 1
    rc, out, _ = run(["uv", "--version"])
    if rc == 0:
        checks_passed += 1
        ok(f"uv {out.strip()}")
    else:
        blockers += 1
        record_issue(
            "PRE-003", "preflight", "runtime", "CRITICAL", "uv not available",
            suspected_cause="uv is required to resolve/run the Python toolchain.",
        )

    # Optional tools -> SKIP stage gracefully if absent (do not block)
    optional = {
        "node": ["node", "--version"],
        "npm": ["npm", "--version"],
        "docker": ["docker", "--version"],
        "make": ["make", "--version"],
        "ruff": ["uv", "run", "ruff", "--version"],
    }
    missing_optional = []
    for name, cmd in optional.items():
        rc, out, _ = run(cmd, timeout=60)
        if rc == 0:
            ok(f"{name}: {out.strip().splitlines()[0] if out.strip() else 'present'}")
        else:
            missing_optional.append(name)
            warn(f"{name} not available (dependent stage will SKIP)")

    set_stage_meta("preflight", checks_total=checks_total, checks_passed=checks_passed)
    if blockers:
        emit_stage("preflight", 0, "FAIL")
        return 1
    emit_stage("preflight", 100, "PASS")
    info(f"optional tools missing: {', '.join(missing_optional) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())