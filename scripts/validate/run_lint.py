"""Lint stage: ruff (Python) + eslint (frontend). Collect-all, fail-fast OFF."""
from __future__ import annotations

import re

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

MAX_RECORDED = 25


def run_ruff() -> tuple[bool, int, int]:
    """Return (executed, passed_checks, total_checks)."""
    if not (ROOT / "ruff.toml").exists() and not (ROOT / "pyproject.toml").exists():
        return False, 0, 0
    candidates = [
        ["uv", "run", "ruff", "check", ".", "--output-format", "concise"],
        ["ruff", "check", ".", "--output-format", "concise"],
    ]
    for cmd in candidates:
        rc, out, err = run(cmd, timeout=300)
        text = (out or "") + (err or "")
        if rc == 127 or "program not found" in text.lower() or "failed to spawn" in text.lower():
            continue  # tool not installed, try next candidate
        # ruff: 0 = clean, 1 = violations, 2 = error
        if rc in (0, 1):
            violations = _parse_ruff(text)
            if rc == 0:
                ok(f"ruff clean ({' '.join(cmd[:3])})")
                return True, 1, 1
            warn(f"ruff reported {len(violations)} violation(s)")
            for i, v in enumerate(violations[:MAX_RECORDED]):
                record_issue(
                    f"LINT-R-{i:03d}", "lint", "lint", "MEDIUM",
                    v["msg"], suspected_cause="Static-analysis violation (ruff).",
                    evidence=v["loc"], file=v["file"], line=v["line"],
                )
            return True, 0, 1
        # rc == 2 or other -> ruff itself failed; record but don't crash
        warn(f"ruff invocation failed rc={rc}: {text.strip()[:200]}")
        return True, 0, 1
    info("ruff not available -> skipping python lint")
    return False, 0, 0


def _parse_ruff(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = re.match(r"^(?P<file>[^:]+):(?P<line>\d+):\d+:\s*(?P<code>[A-Z]+\d+)\s+(?P<msg>.*)$", line.strip())
        if m:
            out.append(
                {
                    "file": m.group("file"),
                    "line": int(m.group("line")),
                    "msg": f"{m.group('code')} {m.group('msg')}",
                    "loc": line.strip(),
                }
            )
    return out


def run_eslint() -> tuple[bool, int, int]:
    frontend = ROOT / "frontend"
    if not (frontend / "package.json").exists():
        return False, 0, 0
    rc, out, err = run(["npm", "run", "lint"], cwd=frontend, timeout=300)
    if rc == 127:
        info("npm not available -> skipping frontend lint")
        return False, 0, 0
    text = (out or "") + (err or "")
    if rc == 0:
        ok("eslint clean")
        return True, 1, 1
    # eslint prints problems; count them
    problems = re.findall(r"(\d+)\s+problems?\s*\(", text)
    n = int(problems[0]) if problems else 1
    warn(f"eslint reported {n} problem(s)")
    record_issue(
        "LINT-E-000", "lint", "lint", "MEDIUM",
        f"eslint reported {n} problem(s)",
        suspected_cause="Frontend lint violation. Run `npm run lint` in frontend/.",
        evidence=text.strip()[:400],
    )
    return True, 0, 1


def main() -> int:
    header("Lint")
    executed = 0
    passed = 0
    total = 0
    for fn in (run_ruff, run_eslint):
        ex, p, t = fn()
        if ex:
            executed += 1
            passed += p
            total += t
    set_stage_meta("lint", checks_total=total, checks_passed=passed)
    if executed == 0:
        record_issue(
            "LINT-000", "lint", "lint", "INFO",
            "no linters available (ruff/eslint missing)",
            suspected_cause="Install ruff and frontend dev deps to enable lint.",
        )
        emit_stage("lint", 100, "SKIP")
        return 0
    emit_stage("lint", pct(passed, total), "PASS" if passed == total else "FAIL")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())