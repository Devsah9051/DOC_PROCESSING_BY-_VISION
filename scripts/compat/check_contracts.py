"""Compatibility & contract checks (Compat stage).

Detects the known landmine classes without modifying application logic:
  * config.yaml <-> Config parity, dead keys, silent getattr reads
  * weight keys vs RULES registry IDs
  * Phase1Output schema + OcrBox.word_id (Stage4/5 OCR-only dependency)
  * status vocabulary consistency
  * OpenAPI snapshot diff (fastapi.testclient / app.openapi)
  * uv.lock drift
  * .env.example vs docker-compose credential mismatch
  * DEBUGGING_REPORT claims not backed by code (heuristic, LOW)

Writes scripts/compat/openapi.snapshot.json (bootstrap) and
.validate/artifacts/compat-diff.json. Emits the STAGE compat line.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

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
    write_artifact,
)

CONFIG_YAML = ROOT / "config" / "config.yaml"
SNAPSHOT = ROOT / "scripts" / "compat" / "openapi.snapshot.json"

# Keys intentionally inert (marked DEPRECATED in config.yaml).
DEAD_ALLOWLIST = {"scan_poll_interval", "scan_max_attempts"}

_local_issues: list[dict] = []


def _add(issue_id, category, severity, message, cause, evidence="", file="", line=None):
    record_issue(issue_id, "compat", category, severity, message, cause, evidence, file, line)
    _local_issues.append(
        {
            "id": issue_id,
            "category": category,
            "severity": severity,
            "message": message,
            "suspected_cause": cause,
            "evidence": evidence,
            "file": file,
            "line": line,
        }
    )


def _load_yaml() -> dict:
    import yaml

    return yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8")) or {}


def _config_fields() -> set[str]:
    from dataclasses import fields

    from app.config import Config

    return {f.name for f in fields(Config)}


def check_config_parity() -> None:
    data = _load_yaml()
    fields = _config_fields()
    yaml_keys = set(data.keys())
    missing_in_config = sorted(yaml_keys - fields)
    missing_in_yaml = sorted(fields - yaml_keys)
    if missing_in_config:
        _add(
            "COMPAT-CFG-001", "config", "MEDIUM",
            f"config.yaml keys not in Config dataclass: {missing_in_config}",
            "Config parity drift: these YAML keys are silently ignored by Config.load().",
            evidence=", ".join(missing_in_config), file="config/config.yaml",
        )
    if missing_in_yaml:
        _add(
            "COMPAT-CFG-002", "config", "LOW",
            f"Config fields absent from config.yaml (using defaults): {missing_in_yaml}",
            "Config parity drift: defaults are implicit; add to YAML for visibility.",
            evidence=", ".join(missing_in_yaml), file="app/config.py",
        )
    if not missing_in_config and not missing_in_yaml:
        ok("config.yaml <-> Config parity OK")


def _iter_code_files():
    for base in ("app", "stages"):
        for p in (ROOT / base).rglob("*.py"):
            if p.name == "config.py" and base == "app":
                continue  # definition site, not usage
            yield p


def check_dead_config_keys() -> None:
    data = _load_yaml()
    code_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in _iter_code_files())
    dead = []
    for key in data.keys():
        if key in DEAD_ALLOWLIST or isinstance(data[key], dict):
            continue
        # Count any attribute access (.key) or string-key access ("key") outside
        # config.py. Using a broad pattern avoids false positives from aliases
        # like `cfg.<key>`; only truly unreferenced keys are flagged.
        used = re.search(rf"\.{re.escape(key)}\b", code_blob) or re.search(
            rf"[\"']{re.escape(key)}[\"']", code_blob
        )
        if not used:
            dead.append(key)
    if dead:
        _add(
            "COMPAT-CFG-003", "config", "LOW",
            f"dead config keys (defined, never read via config.<key>): {sorted(dead)}",
            "Dead config: remove the key or wire it into the stage that needs it.",
            evidence=", ".join(sorted(dead)), file="config/config.yaml",
        )
    else:
        ok("no dead config keys")


def check_missing_config_reads() -> None:
    fields = _config_fields()
    pattern = re.compile(r"getattr\(\s*config\s*,\s*[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']")
    seen: dict[str, str] = {}
    for p in _iter_code_files():
        for m in pattern.finditer(p.read_text(encoding="utf-8", errors="ignore")):
            attr = m.group(1)
            if attr not in fields:
                seen.setdefault(attr, str(p.relative_to(ROOT)))
    for attr, where in seen.items():
        _add(
            "COMPAT-CFG-004", "config", "MEDIUM",
            f"code reads config.{attr} via getattr but Config has no such field",
            "Silent fallback: getattr(config, 'X', default) always returns the default. "
            "Add the field to Config/config.yaml or remove the read.",
            evidence=f"{attr} @ {where}", file=where,
        )
    if not seen:
        ok("no silent getattr config reads")


def check_weight_rule_mismatch() -> None:
    data = _load_yaml()
    weights = set((data.get("weights") or {}).keys())
    try:
        from stages.s2_verify.rules_engine import RULES

        rule_ids = set(RULES.keys())
    except Exception as exc:  # pragma: no cover
        _add("COMPAT-W-000", "config", "MEDIUM", f"could not import RULES: {exc}",
             "rules_engine import failed.", file="stages/s2_verify/rules_engine.py")
        return
    norm = lambda s: s.lower()  # noqa: E731
    w_norm = {norm(k): k for k in weights}
    r_norm = {norm(k): k for k in rule_ids}
    only_weights = sorted(set(w_norm) - set(r_norm))
    only_rules = sorted(set(r_norm) - set(w_norm))
    # compute_verdict scores every rule from the RULES registry FIRST
    # (stages/s2_verify/verdict_engine.py); config.weights is only a fallback
    # for an ID with no RULES entry. So the scoring contract is: every rule ID
    # the stages emit has a RULES entry. Emitted IDs = string literals passed
    # as the first element of a flag tuple or RuleFlag(...).
    emitted = set()
    for path in _iter_code_files():
        if "stages" not in path.parts:
            continue
        txt = path.read_text(encoding="utf-8", errors="ignore")
        emitted |= set(re.findall(r'(?:flags\.append\(\(|RuleFlag\()\s*"([A-Z][A-Z0-9_]+)"', txt))
    unscored = sorted(emitted - rule_ids)
    if unscored:
        _add(
            "COMPAT-W-001", "config", "HIGH",
            f"rule IDs emitted without a RULES registry entry: {unscored}",
            "compute_verdict falls back to config.weights (default 1.0) for IDs missing from "
            "RULES, so these rules are scored by accident. Add them to RULES.",
            evidence=f"unscored={unscored}", file="stages/s2_verify/rules_engine.py",
        )
    else:
        ok(f"every emitted rule ID ({len(emitted)}) has a RULES entry")
    if only_weights or only_rules:
        _add(
            "COMPAT-W-002", "config", "LOW",
            "legacy config.weights keys differ from RULES IDs (fallback table only)",
            "config.weights is consulted only for IDs missing from RULES; the RULES weights are "
            "authoritative. Kept for compatibility (additive-only rule).",
            evidence=f"weights_only={only_weights} rules_only={only_rules}",
            file="config/config.yaml",
        )


def check_phase1_schema() -> None:
    from dataclasses import fields as dc_fields

    from app.schemas import Phase1Output
    from stages.s2_verify.ocr import OcrBox

    required = ["sections", "tokens", "verdict", "versions", "timings_ms",
                "prev_hash", "report_hash", "signature"]
    fields = set(Phase1Output.model_fields.keys())
    missing = [r for r in required if r not in fields]
    if missing:
        _add("COMPAT-SC-001", "schema", "HIGH",
             f"Phase1Output missing required fields: {missing}",
             "Schema drift: Phase1Output no longer satisfies the spec contract.",
             evidence=", ".join(missing), file="app/schemas.py")
    else:
        ok("Phase1Output required fields present")

    # OcrBox is the raw engine reading; app.pipeline._clean_words converts every
    # OCR-only box into a word record with a word_id before Stages 4/5.
    ocr_fields = {f.name for f in dc_fields(OcrBox)}
    wid = None
    if "word_id" not in ocr_fields:
        try:
            from app.pipeline import _clean_words
            box = OcrBox(page=0, bbox=[10.0, 10.0, 60.0, 20.0], text="Python", confidence=0.9)
            recs = _clean_words([], [box])
            wid = getattr(recs[0], "word_id", None) if recs else None
        except Exception as exc:  # pragma: no cover
            wid = None
            _add("COMPAT-SC-000", "schema", "MEDIUM", f"could not exercise _clean_words: {exc}",
                 "app.pipeline import failed.", file="app/pipeline.py")
    if "word_id" in ocr_fields or wid:
        ok("OCR-only words reach Stages 4/5 with a word_id")
    else:
        _add("COMPAT-SC-002", "schema", "HIGH",
             "OCR-only words reach Stages 4/5 without a word_id",
             "app.pipeline._clean_words must convert every OcrBox into a word record with a "
             "word_id (or OcrBox must carry one).",
             file="app/pipeline.py")


def check_status_vocab() -> None:
    import typing

    from app.schemas import FileState, Status, VerdictStatus

    def literals(tp) -> set[str]:
        return set(typing.get_args(tp))

    core = {"CLEAN", "REVIEW", "QUARANTINE"}
    status = literals(Status)
    vstatus = literals(VerdictStatus)
    risk = literals(FileState.model_fields["risk_tier"].annotation)
    problems = []
    if not core <= status:
        problems.append(f"Status missing {sorted(core - status)}")
    if not core <= vstatus:
        problems.append(f"VerdictStatus missing {sorted(core - vstatus)}")
    if not core <= risk:
        problems.append(f"FileState.risk_tier missing {sorted(core - risk)}")
    if problems:
        _add("COMPAT-SV-001", "schema", "HIGH",
             "status vocabulary inconsistent: " + "; ".join(problems),
             "Risk-tier vocabulary diverged from spec (CLEAN/REVIEW/QUARANTINE).",
             evidence="; ".join(problems), file="app/schemas.py")
    else:
        ok("status vocabulary consistent (CLEAN/REVIEW/QUARANTINE)")


def check_openapi_snapshot() -> None:
    try:
        from app.main import app

        spec = app.openapi()
    except Exception as exc:
        _add("COMPAT-OP-000", "contract", "MEDIUM", f"could not build OpenAPI: {exc}",
             "app.main import/openapi() failed.", file="app/main.py")
        return
    current_paths = sorted(spec.get("paths", {}).keys())
    current_schemas = sorted((spec.get("components", {}).get("schemas") or {}).keys())
    if not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(json.dumps({"paths": current_paths, "schemas": current_schemas}, indent=2), encoding="utf-8")
        info(f"bootstrapped OpenAPI snapshot -> {SNAPSHOT.relative_to(ROOT)}")
        ok("openapi snapshot baseline created")
        return
    base = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    base_paths = set(base.get("paths", []))
    base_schemas = set(base.get("schemas", []))
    added = sorted(set(current_paths) - base_paths)
    removed = sorted(base_paths - set(current_paths))
    s_added = sorted(set(current_schemas) - base_schemas)
    s_removed = sorted(base_schemas - set(current_schemas))
    diff = {
        "paths_added": added, "paths_removed": removed,
        "schemas_added": s_added, "schemas_removed": s_removed,
    }
    write_artifact("compat-diff.json", diff)
    if added or removed or s_added or s_removed:
        _add("COMPAT-OP-001", "contract", "MEDIUM",
             "OpenAPI contract drift vs snapshot",
             "HTTP contract changed. Re-baseline the snapshot only if intentional.",
             evidence=json.dumps(diff), file="scripts/compat/openapi.snapshot.json")
    else:
        ok("OpenAPI matches snapshot")


def check_lockfile() -> None:
    rc, out, err = run(["uv", "lock", "--check"], timeout=120)
    if rc == 127:
        warn("uv not available: lockfile sync not checked (SKIP)")
        return
    if rc == 0:
        ok("uv.lock in sync with pyproject.toml")
    else:
        _add("COMPAT-LK-001", "lockfile", "HIGH",
             "uv.lock is out of sync with pyproject.toml",
             "Lockfile drift: run `uv lock` and commit the result.",
             evidence=((out or "") + (err or "")).strip()[:300], file="uv.lock")


def check_creds() -> None:
    env = (ROOT / ".env.example").read_text(encoding="utf-8", errors="ignore")
    comp = (ROOT / "docker-compose.yml").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"DATABASE_URL=postgresql://[^:]+:([^@]+)@", env)
    env_pw = m.group(1) if m else None
    m2 = re.search(r"POSTGRES_PASSWORD:\s*(\S+)", comp)
    comp_pw = m2.group(1) if m2 else None
    if env_pw and comp_pw and env_pw != comp_pw:
        _add("COMPAT-CR-001", "credentials", "CRITICAL",
             f"credential mismatch: .env.example password '{env_pw}' != compose '{comp_pw}'",
             "Local integration will fail auth. Read creds from env/compose and make "
             "them agree (never commit real secrets).",
             evidence=f".env.example={env_pw} compose={comp_pw}",
             file=".env.example")
    else:
        ok("credentials consistent (.env.example vs compose)")


def check_debugging_claims() -> None:
    report = ROOT / "DEBUGGING_REPORT.md"
    if not report.exists():
        return
    text = report.read_text(encoding="utf-8", errors="ignore")
    # Symbols the report claims to have fixed; verify presence in code.
    claimed = set(re.findall(r"`([a-z_][a-z0-9_]{3,})`", text))
    interesting = {"word_id", "skills", "suspicious_score", "max_pdf_objects",
                   "ocr_timeout", "verifier_enabled", "parser_build_id"}
    code_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in _iter_code_files())
    for sym in sorted(claimed & interesting):
        if sym not in code_blob:
            _add("COMPAT-DR-001", "docs", "LOW",
                 f"DEBUGGING_REPORT references `{sym}` but it is absent from code",
                 "Doc claims a fix that is not in code. Implement it or correct the doc.",
                 evidence=sym, file="DEBUGGING_REPORT.md")
    ok("debugging-report claim scan complete")


CHECKS = [
    check_config_parity,
    check_dead_config_keys,
    check_missing_config_reads,
    check_weight_rule_mismatch,
    check_phase1_schema,
    check_status_vocab,
    check_openapi_snapshot,
    check_lockfile,
    check_creds,
    check_debugging_claims,
]


def main() -> int:
    header("Compat")
    # compat-diff.json is always written (even if empty) for the report artifact.
    write_artifact("compat-diff.json", {"paths_added": [], "paths_removed": [],
                                        "schemas_added": [], "schemas_removed": []})
    total = len(CHECKS)
    passed = 0
    for check in CHECKS:
        before = len(_local_issues)
        try:
            check()
        except Exception as exc:  # a crashing check is itself a failure
            _add(f"COMPAT-ERR-{check.__name__}", "runtime", "HIGH",
                 f"check {check.__name__} crashed: {exc}",
                 "Compat check raised; inspect traceback.", file="scripts/compat/check_contracts.py")
        if len(_local_issues) == before:
            passed += 1

    blocking = [i for i in _local_issues if i["severity"] in ("CRITICAL", "HIGH")]
    set_stage_meta("compat", checks_total=total, checks_passed=passed)
    status = "PASS" if not blocking else "FAIL"
    emit_stage("compat", pct(passed, total), status)
    if blocking:
        warn(f"compat: {len(blocking)} blocking issue(s)")
    else:
        ok("compat checks passed")
    # Non-zero exit only matters for direct invocation; the gate aggregates.
    return 0 if not blocking else 1


if __name__ == "__main__":
    sys.exit(main())