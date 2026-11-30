"""Report stage: aggregate state, compute weighted %, rank issues, emit report.

Artifacts (in .validate/artifacts/):
  * validation-report.json  (schema: report.schema.json)
  * junit.xml               (from unit stage)
  * compat-diff.json        (from compat stage)

Exit code 0 only if every stage passed and there are no blocking issues.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from _common import (
    ARTIFACT_DIR,
    ROOT,
    SEVERITY_RANK,
    STAGE_ORDER,
    STAGE_WEIGHTS,
    emit_stage,
    header,
    info,
    load_state,
    run,
    write_artifact,
)
from error_framework import enrich, is_blocking


def _git_sha() -> str:
    rc, out, _ = run(["git", "rev-parse", "HEAD"], timeout=15)
    return out.strip() if rc == 0 else "unknown"


def _overall_pct(stages: dict) -> float:
    num = 0.0
    den = 0
    for name in STAGE_ORDER:
        st = stages.get(name)
        if not st or st.get("status") == "SKIP":
            continue
        w = STAGE_WEIGHTS[name]
        num += w * float(st.get("pct", 0))
        den += w
    if den == 0:
        return 100.0
    return round(num / den, 1)


def main() -> int:
    header("Report")
    state = load_state()
    stages = state.get("stages", {})
    issues = [enrich(i) for i in state.get("issues", [])]

    ranked = sorted(
        issues,
        key=lambda i: (SEVERITY_RANK.get(i["severity"], 9), i.get("stage", ""), i.get("id", "")),
    )

    any_fail = any(st.get("status") == "FAIL" for st in stages.values())
    blocking = [i for i in issues if is_blocking(i)]
    gate = "BLOCK" if (any_fail or blocking) else "PASS"
    exit_code = 0 if gate == "PASS" else 1
    overall = _overall_pct(stages)

    stage_list = []
    for name in STAGE_ORDER:
        st = stages.get(name, {"status": "SKIP", "pct": 0})
        stage_list.append(
            {
                "name": name,
                "status": st.get("status", "SKIP"),
                "pct": st.get("pct", 0),
                "duration_s": st.get("duration_s"),
                "checks_total": st.get("checks_total"),
                "checks_passed": st.get("checks_passed"),
            }
        )

    report = {
        "schema_version": "1.0",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git_sha": _git_sha(),
        "overall_pct": overall,
        "gate": gate,
        "exit_code": exit_code,
        "weights": STAGE_WEIGHTS,
        "stages": stage_list,
        "issues": issues,
        "ranked_issues": ranked,
    }

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / "validation-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    # Ensure the other two artifacts exist for upload.
    if not (ARTIFACT_DIR / "junit.xml").exists():
        (ARTIFACT_DIR / "junit.xml").write_text("<testsuites/>", encoding="utf-8")
    if not (ARTIFACT_DIR / "compat-diff.json").exists():
        (ARTIFACT_DIR / "compat-diff.json").write_text("{}", encoding="utf-8")

    # Human summary
    print("\nRanked issues (CRITICAL -> LOW):", flush=True)
    if not ranked:
        print("  (none)", flush=True)
    for i in ranked:
        print(
            f"  [{i['severity']:<8}] {i['id']:<18} {i['stage']:<11} "
            f"{i['category']:<11} {i['message'][:90]}",
            flush=True,
        )
    counts = {sev: sum(1 for i in issues if i["severity"] == sev)
              for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")}
    info("severity counts: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    info(f"overall={overall}% gate={gate} exit={exit_code}")
    info(f"artifacts: {ARTIFACT_DIR.relative_to(ROOT)}")

    emit_stage("report", 100, "PASS")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())