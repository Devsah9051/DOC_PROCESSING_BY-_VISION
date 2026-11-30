"""Build stage: frontend `npm run build` (tsc && vite build). Fail-fast ON.

Stops at the first error (install or build). SKIPs cleanly if node/npm absent.
"""
from __future__ import annotations

from _common import (
    ROOT,
    emit_stage,
    header,
    info,
    ok,
    record_issue,
    run,
    set_stage_meta,
    warn,
)

FRONTEND = ROOT / "frontend"


def main() -> int:
    header("Build (fail-fast)")
    if not (FRONTEND / "package.json").exists():
        info("frontend/package.json missing -> build SKIP")
        emit_stage("build", 100, "SKIP")
        return 0

    rc, out, _ = run(["npm", "--version"], timeout=30)
    if rc == 127:
        info("npm not available -> skipping build stage")
        record_issue(
            "BUILD-000", "build", "build", "INFO",
            "npm not available; build skipped",
            suspected_cause="Install Node.js to build the frontend.",
        )
        emit_stage("build", 100, "SKIP")
        return 0

    # Fail-fast: stop on first failing command.
    if not (FRONTEND / "node_modules").exists():
        rc, out, err = run(["npm", "install"], cwd=FRONTEND, timeout=600)
        if rc != 0:
            record_issue(
                "BUILD-001", "build", "build", "CRITICAL",
                "npm install failed",
                suspected_cause="Dependency install failed (lockfile/registry).",
                evidence=((out or "") + (err or ""))[-400:],
            )
            emit_stage("build", 0, "FAIL")
            return 1
        ok("dependencies installed")

    rc, out, err = run(["npm", "run", "build"], cwd=FRONTEND, timeout=600)
    text = (out or "") + (err or "")
    if rc != 0:
        first = _first_error(text)
        record_issue(
            "BUILD-002", "build", "build", "CRITICAL",
            f"npm run build failed: {first}",
            suspected_cause="tsc/vite build error (types or module resolution).",
            evidence=text.strip()[-600:],
        )
        warn("build failed (fail-fast)")
        emit_stage("build", 0, "FAIL")
        return 1

    ok("build succeeded")
    set_stage_meta("build", checks_total=1, checks_passed=1)
    emit_stage("build", 100, "PASS")
    return 0


def _first_error(text: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if "error" in s.lower() and s:
            return s[:160]
    return "unknown build error"


if __name__ == "__main__":
    raise SystemExit(main())