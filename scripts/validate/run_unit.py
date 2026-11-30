"""Unit stage: full pytest run over tests/ (collect-all, fail-fast OFF).

Writes JUnit XML to .validate/artifacts/junit.xml for the report stage.
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

from _common import (
    ARTIFACT_DIR,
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

MAX_RECORDED = 30


def main() -> int:
    header("Unit")
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    junit = ARTIFACT_DIR / "junit.xml"
    env = {"PYTHONPATH": str(ROOT)}
    # -p no:cacheprovider keeps runs deterministic/offline-friendly.
    cmd = [
        "uv", "run", "pytest", "tests/", "-q",
        "-p", "no:cacheprovider",
        f"--junitxml={junit}",
    ]
    rc, out, err = run(cmd, timeout=900, env=env)
    text = (out or "") + "\n" + (err or "")

    if rc == 127:
        info("pytest/uv not available -> skipping unit stage")
        emit_stage("unit", 100, "SKIP")
        return 0

    passed, failed, skipped = _parse_junit(junit)
    if passed == 0 and failed == 0 and skipped == 0:
        # Fallback: parse the summary line
        passed, failed, skipped = _parse_summary(text)

    total = passed + failed
    info(f"unit: {passed} passed, {failed} failed, {skipped} skipped")

    for i, (name, msg) in enumerate(_junit_failures(junit)[:MAX_RECORDED]):
        record_issue(
            f"UNIT-{i:03d}", "unit", "unit", "HIGH",
            f"{name}: {msg.splitlines()[0] if msg else 'failed'}",
            suspected_cause="Unit test regression. Reproduce with `pytest tests/ -q`.",
            evidence=msg[:400], file="tests/",
        )

    set_stage_meta("unit", checks_total=total, checks_passed=passed)
    status = "PASS" if failed == 0 and total > 0 else ("SKIP" if total == 0 else "FAIL")
    emit_stage("unit", pct(passed, total), status)
    if failed:
        warn(f"{failed} unit test(s) failed")
    else:
        ok("all unit tests passed")
    return 0 if failed == 0 else 1


def _parse_junit(path) -> tuple[int, int, int]:
    if not path.exists():
        return 0, 0, 0
    try:
        tree = ET.parse(path)
    except Exception:
        return 0, 0, 0
    root = tree.getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    passed = failed = skipped = 0
    for s in suites:
        for tc in s.findall("testcase"):
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed += 1
            elif tc.find("skipped") is not None:
                skipped += 1
            else:
                passed += 1
    return passed, failed, skipped


def _junit_failures(path) -> list[tuple[str, str]]:
    if not path.exists():
        return []
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return []
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    out = []
    for s in suites:
        for tc in s.findall("testcase"):
            f = tc.find("failure")
            e = tc.find("error")
            node = f if f is not None else e
            if node is not None:
                out.append((tc.get("classname", "") + "::" + tc.get("name", ""), node.text or ""))
    return out


def _parse_summary(text: str) -> tuple[int, int, int]:
    import re

    m = re.search(r"(\d+) passed", text)
    p = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) failed", text)
    f = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) skipped", text)
    s = int(m.group(1)) if m else 0
    return p, f, s


if __name__ == "__main__":
    raise SystemExit(main())