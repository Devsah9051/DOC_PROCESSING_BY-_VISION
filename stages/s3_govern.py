from __future__ import annotations

from typing import Optional

from app import db
from app.config import config
from app.hash import idem_hash, state_hash, domain_hash
from app.log import append_log
from app.schemas import (
    Verdict, FileState, Finding,
)
from stages.s3_govern_services import (
    get_version_service, get_job_service, get_near_dup_service,
)

# --- Section 7.4: Suspicion rating weights ---
# Weights keyed by severity (policy values).
# One High finding alone → quarantine threshold; one Medium alone → review threshold.
# Thresholds come from config (config.yaml); defaults match previous constants.
SEVERITY_WEIGHTS = {
    "High": 5.0,
    "Medium": 2.0,
    "Low": 1.0,
    "Informational": 0.0,
}

# Read from config; fall back to previous effective values if not set
REVIEW_THRESHOLD = config.review_threshold   # one Medium finding alone reaches review
QUARANTINE_THRESHOLD = config.quarantine_threshold  # one High finding alone reaches quarantine


def _severity_to_weight(severity: str) -> float:
    return float(SEVERITY_WEIGHTS.get(severity, 1.0))


def compute_suspicion(findings: list[Finding]) -> tuple[float, str, list[str]]:
    """Compute suspicion total from findings (Section 7.4).

    Returns (total, tier, rule_ids).
    One finding = one region per type, capped per type.
    Informational flags weigh 0.
    """
    total = 0.0
    rule_ids: list[str] = []
    # Cap per finding type to prevent a large harmless block from reaching QUARANTINE alone
    type_caps: dict[str, int] = {
        "INJECTION_STRONG": 1,
        "INJECTION_WEAK": 5,
        "TINY_FONT": 3,
        "NOT_VISIBLE": 3,
        "TEXT_SOURCE": 3,
        "HIDDEN_TEXT": 1,
        "MISMATCH": 3,
        "SCAN_INFECTED": 1,
        "CDR_APPLIED": 1,
    }
    type_counts: dict[str, int] = {}
    for f in findings:
        if f.severity in ("Informational",):
            continue  # weigh 0
        rule_id = f.rule_id
        cap = type_caps.get(rule_id, 3)
        type_counts[rule_id] = type_counts.get(rule_id, 0) + 1
        if type_counts[rule_id] > cap:
            continue  # cap reached, skip additional instances
        w = _severity_to_weight(f.severity)
        total += w
        rule_ids.append(rule_id)

    if total >= QUARANTINE_THRESHOLD:
        tier = "QUARANTINE"
    elif total >= REVIEW_THRESHOLD:
        tier = "REVIEW"
    else:
        tier = "CLEAN"
    return total, tier, rule_ids


def govern_pre(upload_id: str, sha256: str, config, scan_findings: list | None = None, version_seq: int = 0) -> dict:
    """Stage 3 pre-gate (Section 7.2).

    Runs before any parsing. Decides whether this version should continue.
    Returns {"proceed": bool, "reason": str}.
    """
    import time

    t0 = time.time()

    # Idempotency key (Section 7.2, 4.1): SHA-256(egca/idem/v1 + 0x00 + version_id + ":" + parser_build_id)
    # parser_build_id is a domain hash of all config values that affect parsing output.
    parser_build_id = domain_hash("parser", {
        "pipeline": getattr(config, "pipeline_version", "1.0.0"),
        "rules": getattr(config, "rules_version", "1.0.0"),
        "dpi": getattr(config, "dpi", 150),
        "weights": dict(sorted(getattr(config, "weights", {}).items())),
        "thresholds": {
            "suspicious": getattr(config, "suspicious_score", 5.0),
            "review": getattr(config, "review_threshold", 2.0),
            "quarantine": getattr(config, "quarantine_threshold", 5.0),
        },
    })
    idem_key = idem_hash(upload_id, parser_build_id)

    # Check idempotency / result cache
    cached = db.cache_get(sha256, config.pipeline_version, config.rules_version, parser_build_id)
    if cached is not None:
        append_log("GATE_DECISION", {
            "upload_id": upload_id,
            "sha256": sha256,
            "decision": "CACHE_HIT",
            "idem_key": idem_key,
        })
        return {"proceed": True, "reason": "cache_hit", "cached_output": cached}

    # Consider Stage 1 scan findings (synchronous scan + CDR already applied)
    # High-severity findings already blocked at Stage 1 (BLOCKED → QUARANTINE).
    # Medium-severity findings → REVIEW tier.
    review_findings = []
    if scan_findings:
        for f in scan_findings:
            if f.get("severity") == "Medium":
                review_findings.append(f)
    if review_findings:
        append_log("GATE_DECISION", {
            "upload_id": upload_id,
            "sha256": sha256,
            "decision": "PRE_GATE_REVIEW",
            "review_findings": [f["rule_id"] for f in review_findings],
            "idem_key": idem_key,
        })
        return {"proceed": True, "reason": "pre_gate_review", "review_findings": review_findings}

    # Epoch fencing (Section 7.2): reject older versions
    version_service = get_version_service(config)
    if not version_service.is_latest_version(sha256, version_seq):
        append_log("GATE_DECISION", {
            "upload_id": upload_id, "sha256": sha256,
            "decision": "SUPERSEDED", "idem_key": idem_key,
        })
        return {"proceed": False, "reason": "superseded_by_newer_version"}

    # State watcher (Section 7.2): JOB_CLOSED / APPLICATION_WITHDRAWN -> ARCHIVED_INACTIVE
    job_service = get_job_service(config)
    job_open, job_reason = job_service.is_job_open(upload_id)
    if not job_open:
        append_log("GATE_DECISION", {
            "upload_id": upload_id, "sha256": sha256,
            "decision": "ARCHIVED_INACTIVE", "reason": job_reason, "idem_key": idem_key,
        })
        return {"proceed": False, "reason": f"archived_inactive: {job_reason}"}

    append_log("GATE_DECISION", {
        "upload_id": upload_id,
        "sha256": sha256,
        "decision": "PRE_GATE_PASS",
        "idem_key": idem_key,
        "elapsed_ms": round((time.time() - t0) * 1000, 2),
    })
    return {"proceed": True, "reason": "pre_gate_passed"}


def govern_post(
    upload_id: str,
    sha256: str,
    verdict: Verdict,
    quarantine_payload: Optional[str] = None,
    scan_findings: list | None = None,
    cdr_applied: bool = False,
) -> dict:
    """Stage 3 post-gate (Section 7.2).

    Runs after Stage 2. Universal injection scan, suspicion rating, file state.
    Returns {"proceed": bool, "reason": str, "file_state": FileState | None}.
    """
    import time

    t0 = time.time()

    # Universal injection scan (Section 7.3) - already run in Stage 2 via flags;
    # here we consolidate findings into the file state.

    # Build findings from verdict rules + flags - deduplicate by rule_id
    findings: list[Finding] = []
    seen_rules = set()

    # Map rule_id to its evidence from verdict.reasons (skip threshold reason at index 0)
    rule_evidence = {}
    if verdict.reasons:
        # First reason is threshold reason (weighted_score=... or INJECTION_STRONG:... or HARD_RULE:...)
        # Subsequent reasons are "RULE_ID: evidence" pairs
        for reason in verdict.reasons[1:]:
            if ": " in reason:
                rule_id, evidence = reason.split(": ", 1)
                rule_evidence[rule_id] = evidence

    # P0-1: consume Stage 2's real findings (with their real severities) first.
    for vf in (verdict.findings or []):
        if vf.rule_id in seen_rules:
            continue
        seen_rules.add(vf.rule_id)
        findings.append(Finding(
            rule_id=vf.rule_id,
            evidence=vf.evidence,
            severity=vf.severity,
            page=vf.page,
            bbox=vf.bbox,
        ))

    # Fallback for rule ids without a finding: only INJECTION_STRONG is High.
    for rule_id in verdict.rules:
        if rule_id in seen_rules:
            continue
        seen_rules.add(rule_id)
        sev = "High" if rule_id == "INJECTION_STRONG" else "Medium"
        evidence = rule_evidence.get(rule_id, verdict.reasons[0] if verdict.reasons else "")
        findings.append(Finding(rule_id=rule_id, evidence=evidence, severity=sev))

    # Incorporate Stage 1 scan findings (YARA, CDR, etc.) into suspicion rating
    if scan_findings:
        for f in scan_findings:
            sev = f.get("severity", "Medium")
            if sev == "Informational":
                continue  # Informational findings add 0 to suspicion
            rule_id = f.get("rule_id", "SCAN_FINDING")
            # Deduplicate by rule_id
            if rule_id not in seen_rules:
                seen_rules.add(rule_id)
                findings.append(Finding(
                    rule_id=rule_id,
                    evidence=f.get("description", ""),
                    severity=sev,
                ))

    # CDR applied means Stage 1 found medium-severity issues that required sanitization
    # Only add CDR_APPLIED if there are actual Medium findings (not just Informational)
    has_medium = any(f.get("severity") == "Medium" for f in (scan_findings or []))
    if cdr_applied and has_medium:
        if "CDR_APPLIED" not in seen_rules:
            seen_rules.add("CDR_APPLIED")
            findings.append(Finding(
                rule_id="CDR_APPLIED",
                evidence="Stage 1 applied CDR sanitization due to YARA findings",
                severity="Medium",
            ))

    # Stage 3 is the sole tier authority: tier comes from compute_suspicion over
    # consolidated findings (Verdict.findings), not from Stage 2's verdict.status.
    total, tier, rule_ids = compute_suspicion(findings)

    # P0-1: Stage 3 may escalate but never downgrade a Stage 2 QUARANTINE.
    s2_quarantine = verdict.status == "QUARANTINE"
    if s2_quarantine:
        tier = "QUARANTINE"

    # Parse status from verdict (Stage 2 sets parse status)
    parse_status = "PARSED"
    if verdict.status == "QUARANTINE":
        parse_status = "PARSE_FAILED"
    elif tier == "REVIEW":
        parse_status = "REVIEW_HOLD"

    # Build file state (Section 4.2)
    file_state = FileState(
        risk_tier=tier,
        suspicion_status=verdict.status,
        parse_status=parse_status,
        findings=findings,
        warnings=list(verdict.reasons),
    )

    fs_hash = state_hash(file_state.model_dump())

    # Near-duplicate check (Section 7.2 Post-Gate)
    near_dup_service = get_near_dup_service(config)
    is_dup, dup_reason = near_dup_service.is_near_duplicate(sha256, "")
    if is_dup:
        if "NEAR_DUPLICATE" not in seen_rules:
            seen_rules.add("NEAR_DUPLICATE")
            findings.append(Finding(
                rule_id="NEAR_DUPLICATE",
                evidence=dup_reason or "near-duplicate of recent submission",
                severity="Low",
            ))
            total, tier, rule_ids = compute_suspicion(findings)
            if s2_quarantine:
                tier = "QUARANTINE"
            # Recompute tier after near-dup finding
            file_state.risk_tier = tier
            file_state.parse_status = "PARSE_FAILED" if tier == "QUARANTINE" else "REVIEW_HOLD"
            fs_hash = state_hash(file_state.model_dump())

    # Early stop: QUARANTINE does not go to Stage 4 (Section 7.2)
    proceed = tier != "QUARANTINE"
    if proceed:
        reason = "post_gate_passed"
    elif s2_quarantine and total < QUARANTINE_THRESHOLD:
        reason = f"quarantined: stage2_verdict=QUARANTINE (total={total:.1f})"
    else:
        reason = f"quarantined: total={total:.1f} >= {QUARANTINE_THRESHOLD}"

    # Single audit write to governance_audit_log via append_only_log; fail closed (no zero-hash fallback).
    db.audit_insert(upload_id, sha256, tier, rule_ids, quarantine_payload)

    return {"proceed": proceed, "reason": reason, "file_state": file_state}
