"""Integration stage: spin Postgres via docker-compose, init schema, full pytest.

Collect-all (fail-fast OFF). If Docker/compose is unavailable the stage SKIPs
so the gate stays offline-friendly and deterministic.
"""
from __future__ import annotations

import time

from _common import (
    ROOT,
    emit_stage,
    header,
    info,
    ok,
    pct,
    record_issue,
    run,
    set_stage_meta,
    warn,
)

DB_URL = "postgresql://postgres:password@localhost:5432/egca"
COMPOSE = ["docker", "compose"]


def _compose_cmd(*args: str) -> list[str]:
    return [*COMPOSE, *args, "-f", "docker-compose.yml"]


def _docker_available() -> bool:
    rc, _, _ = run(["docker", "version"], timeout=30)
    if rc != 0:
        return False
    rc, out, _ = run(_compose_cmd("version"), timeout=30)
    return rc == 0


def _wait_healthy(timeout_s: int = 60) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        rc, out, _ = run(
            ["docker", "exec", "egca-postgres", "pg_isready", "-U", "postgres"],
            timeout=15,
        )
        if rc == 0:
            return True
        time.sleep(2)
    return False


def main() -> int:
    header("Integration")
    if not _docker_available():
        info("docker/compose not available -> skipping integration stage")
        record_issue(
            "INT-000", "integration", "integration", "INFO",
            "docker/compose unavailable; integration skipped",
            suspected_cause="Install Docker to run Postgres-backed integration tests.",
        )
        emit_stage("integration", 100, "SKIP")
        return 0

    started = False
    try:
        rc, out, err = run(_compose_cmd("up", "-d"), timeout=180)
        if rc != 0:
            record_issue(
                "INT-001", "integration", "integration", "HIGH",
                "docker compose up failed",
                suspected_cause="Compose could not start Postgres (port in use / daemon down).",
                evidence=((out or "") + (err or ""))[:400],
            )
            emit_stage("integration", 0, "FAIL")
            return 1
        started = True

        if not _wait_healthy():
            record_issue(
                "INT-002", "integration", "integration", "HIGH",
                "postgres did not become healthy",
                suspected_cause="Container healthcheck never passed.",
            )
            emit_stage("integration", 0, "FAIL")
            return 1
        ok("postgres healthy")

        rc, out, err = run(
            ["uv", "run", "python", "scripts/init_db.py"],
            timeout=120,
            env={"DATABASE_URL": DB_URL, "PYTHONPATH": str(ROOT)},
        )
        if rc != 0:
            record_issue(
                "INT-003", "integration", "integration", "HIGH",
                "init_db.py failed",
                suspected_cause="Schema creation failed against Postgres.",
                evidence=((out or "") + (err or ""))[:400],
            )
            emit_stage("integration", 0, "FAIL")
            return 1
        ok("schema initialised")

        rc, out, err = run(
            ["uv", "run", "pytest", "tests/", "-q", "-p", "no:cacheprovider"],
            timeout=900,
            env={"DATABASE_URL": DB_URL, "PYTHONPATH": str(ROOT)},
        )
        text = (out or "") + "\n" + (err or "")
        failed = _count(text, "failed")
        passed = _count(text, "passed")
        total = passed + failed
        info(f"integration: {passed} passed, {failed} failed (with DATABASE_URL)")
        if failed:
            record_issue(
                "INT-004", "integration", "integration", "HIGH",
                f"{failed} integration test(s) failed",
                suspected_cause="Postgres-backed test regression (e.g. log chain).",
                evidence=text.strip()[-400:],
            )
        set_stage_meta("integration", checks_total=total, checks_passed=passed)
        emit_stage("integration", pct(passed, total), "PASS" if failed == 0 else "FAIL")
        return 0 if failed == 0 else 1
    finally:
        if started:
            run(_compose_cmd("down"), timeout=120)


def _count(text: str, word: str) -> int:
    import re

    m = re.search(rf"(\d+)\s+{word}", text)
    return int(m.group(1)) if m else 0


if __name__ == "__main__":
    raise SystemExit(main())