from __future__ import annotations

from typing import Optional

from app import db
from app.config import config
from app.hash import idem_hash, state_hash, domain_hash, parser_build_id as compute_parser_build_id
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

# Module-level values are kept for importers; the scorers read the CURRENT config
# (ADR-048: binding at import ignored a runtime / test config change)
REVIEW_THRESHOLD = config.review_threshold   # one Medium finding alone reaches review
QUARANTINE_THRESHOLD = config.quarantine_threshold  # one High finding alone reaches quarantine
_SEV_RANK = {"Informational": 0, "Low": 1, "Medium": 2, "High": 3}


def _tier(total: float) -> str:
    if total >= float(config.quarantine_threshold):
        return "QUARANTINE"
    if total >= float(config.review_threshold):
        return "REVIEW"
    return "CLEAN"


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
    return total, _tier(total), rule_ids


def compute_suspicion_unified(findings: list[Finding]) -> tuple[float, str, list[str]]:
    """ADR-039 P2-13 (behind unified_scoring): ONE scorer. Uses the Stage 2
    RULES registry weights - one weight per rule family, the same way Stage 2
    compute_verdict scores - so Stage 2 and Stage 3 report the same total.
    Rules outside the registry fall back to the severity weights.
    Informational findings weigh 0. Thresholds unchanged."""
    from stages.s2_verify.rules_engine import RULES
    total = 0.0
    rule_ids: list[str] = []
    seen: set[str] = set()
    for f in findings:
        if f.severity in ("Informational",) or f.rule_id in seen:
            continue
        seen.add(f.rule_id)
        entry = RULES.get(f.rule_id)
        w = float(entry[1]) if entry else _severity_to_weight(f.severity)
        total += w
        rule_ids.append(f.rule_id)
    return round(total, 2), _tier(total), rule_ids


def _score(findings: list[Finding]) -> tuple[float, str, list[str]]:
    if getattr(config, "unified_scoring", False):
        return compute_suspicion_unified(findings)
    return compute_suspicion(findings)


def govern_pre(upload_id: str, sha256: str, config, scan_findings: list | None = None, version_seq: int = 0,
               skip_cache: bool = False) -> dict:
    """Stage 3 pre-gate (Section 7.2).

    Runs before any parsing. Decides whether this version should continue.
    Returns {"proceed": bool, "reason": str}.
    """
    import time

    t0 = time.time()

    # Idempotency key (Section 7.2, 4.1): SHA-256(egca/idem/v1 + 0x00 + version_id + ":" + parser_build_id)
    # parser_build_id is a domain hash of all config values that affect parsing output.
    parser_build_id = compute_parser_build_id(config)
    idem_key = idem_hash(upload_id, parser_build_id)

    # Check idempotency / result cache
    # skip_cache: Stage 1 already read the cache for this upload (ADR-039 P3-20)
    cached = None if skip_cache else db.cache_get(sha256, config.pipeline_version, config.rules_version, parser_build_id)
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
    # Epoch fencing (Section 7.2): reject older versions
    version_service = get_version_service(config)
    if not version_service.is_latest_version(sha256, version_seq):
        append_log("GATE_DECISION", {
            "upload_id": upload_id, "sha256": sha256,
            "decision": "SUPERSEDED", "idem_key": idem_key,
        })
        return {"proceed": False, "reason": "superseded_by_newer_version", "state": "SUPERSEDED"}

    # State watcher (Section 7.2): JOB_CLOSED / APPLICATION_WITHDRAWN -> ARCHIVED_INACTIVE
    job_service = get_job_service(config)
    job_open, job_reason = job_service.is_job_open(upload_id)
    if not job_open:
        append_log("GATE_DECISION", {
            "upload_id": upload_id, "sha256": sha256,
            "decision": "ARCHIVED_INACTIVE", "reason": job_reason, "idem_key": idem_key,
        })
        return {"proceed": False, "reason": f"archived_inactive: {job_reason}", "state": "ARCHIVED_INACTIVE"}

    # P1-9: Medium Stage 1 findings -> REVIEW, but only AFTER version/job checks
    if review_findings:
        append_log("GATE_DECISION", {
            "upload_id": upload_id,
            "sha256": sha256,
            "decision": "PRE_GATE_REVIEW",
            "review_findings": [f["rule_id"] for f in review_findings],
            "idem_key": idem_key,
        })
        return {"proceed": True, "reason": "pre_gate_review", "review_findings": review_findings}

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
    clean_artifact_sha256: str = "",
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

    # Fallback for rule ids without a finding: the RULES registry severity
    # (ADR-048: every such rule used to become "Medium", a Low rule included)
    from stages.s2_verify.rules_engine import RULES as _RULES
    for rule_id in verdict.rules:
        if rule_id in seen_rules:
            continue
        seen_rules.add(rule_id)
        sev = _RULES[rule_id][0] if rule_id in _RULES else ("High" if rule_id == "INJECTION_STRONG" else "Medium")
        evidence = rule_evidence.get(rule_id, verdict.reasons[0] if verdict.reasons else "")
        findings.append(Finding(rule_id=rule_id, evidence=evidence, severity=sev))

    # Incorporate Stage 1 scan findings (YARA, CDR, etc.) into suspicion rating
    if scan_findings:
        for f in scan_findings:
            sev = f.get("severity", "Medium")
            if sev == "Informational":
                continue  # Informational findings add 0 to suspicion
            rule_id = f.get("rule_id", "SCAN_FINDING")
            # one finding per rule_id; ADR-048: a duplicate keeps the HIGHER
            # severity (a Stage 1 finding sharing an id with a weaker Stage 2
            # finding used to be dropped)
            if rule_id not in seen_rules:
                seen_rules.add(rule_id)
                findings.append(Finding(
                    rule_id=rule_id,
                    evidence=f.get("description", ""),
                    severity=sev,
                ))
            else:
                for k, ex in enumerate(findings):
                    if ex.rule_id == rule_id and _SEV_RANK.get(sev, 2) > _SEV_RANK.get(ex.severity, 2):
                        findings[k] = Finding(rule_id=rule_id, evidence=f.get("description", "") or ex.evidence,
                                              severity=sev, page=ex.page, bbox=ex.bbox)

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
    total, tier, rule_ids = _score(findings)

    # P0-1 / ADR-046: Stage 3 may escalate but never downgrade Stage 2. Only
    # QUARANTINE used to be kept, so a Stage 2 REVIEW (e.g. LOW_CONTRAST at weight
    # 2.0) came out CLEAN after Stage 3 re-scored it with severity weights.
    _rank = {"CLEAN": 0, "REVIEW": 1, "QUARANTINE": 2}
    s2_quarantine = verdict.status == "QUARANTINE"
    if _rank.get(verdict.status, 0) > _rank.get(tier, 0):
        tier = verdict.status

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
    # ADR-039 P2-12: the service receives the REAL clean artifact hash
    is_dup, dup_reason = near_dup_service.is_near_duplicate(sha256, clean_artifact_sha256 or "")
    if is_dup:
        if "NEAR_DUPLICATE" not in seen_rules:
            seen_rules.add("NEAR_DUPLICATE")
            findings.append(Finding(
                rule_id="NEAR_DUPLICATE",
                evidence=dup_reason or "near-duplicate of recent submission",
                severity="Low",
            ))
            total, tier, rule_ids = _score(findings)
            if _rank.get(verdict.status, 0) > _rank.get(tier, 0):
                tier = verdict.status
            if tier == "CLEAN":
                # a near-duplicate always needs a human look: CLEAN -> REVIEW
                tier = "REVIEW"
            # Recompute tier after near-dup finding
            file_state.risk_tier = tier
            file_state.parse_status = "PARSE_FAILED" if tier == "QUARANTINE" else "REVIEW_HOLD"
            fs_hash = state_hash(file_state.model_dump())

    # Early stop: QUARANTINE does not go to Stage 4 (Section 7.2)
    proceed = tier != "QUARANTINE"
    if proceed:
        reason = "post_gate_passed"
    elif s2_quarantine and total < float(config.quarantine_threshold):
        reason = f"quarantined: stage2_verdict=QUARANTINE (total={total:.1f})"
    else:
        reason = f"quarantined: total={total:.1f} >= {config.quarantine_threshold}"
    if getattr(config, "unified_scoring", False):
        reason = f"{reason} (unified_score={total:.2f})"

    # Single audit write to governance_audit_log via append_only_log; fail closed (no zero-hash fallback).
    db.audit_insert(upload_id, sha256, tier, rule_ids, quarantine_payload)

    return {"proceed": proceed, "reason": reason, "file_state": file_state}
