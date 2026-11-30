from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any


DOMAIN_TAGS = {
    "block": "egca/block/v1",
    "clean": "egca/clean/v1",
    "record": "egca/record/v1",
    "norm": "egca/norm/v1",
    "state": "egca/state/v1",
    "log": "egca/log/v1",
    "idem": "egca/idem/v1",
    "parser": "egca/parser/v1",
    "security": "egca/security/v1",
}


def canonical_bytes(obj: Any) -> bytes:
    """Serialize to canonical JSON: sorted keys, UTF-8, no whitespace, NFC."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    text = unicodedata.normalize("NFC", text)
    return text.encode("utf-8")


def domain_hash(tag: str, payload: Any) -> str:
    """SHA-256(tag + 0x00 + canonical_bytes(payload))."""
    if tag not in DOMAIN_TAGS.values() and tag not in DOMAIN_TAGS:
        raise ValueError(f"unknown domain tag: {tag}")
    # Resolve short tag name to full domain tag if needed
    full_tag = DOMAIN_TAGS.get(tag, tag)
    prefix = full_tag.encode("utf-8") + b"\x00"
    return hashlib.sha256(prefix + canonical_bytes(payload)).hexdigest()


def block_hash(payload: Any) -> str:
    return domain_hash("block", payload)


def clean_hash(payload: Any) -> str:
    return domain_hash("clean", payload)


def record_hash(payload: Any) -> str:
    return domain_hash("record", payload)


def norm_hash(payload: Any) -> str:
    return domain_hash("norm", payload)


def state_hash(payload: Any) -> str:
    return domain_hash("state", payload)


def log_hash(payload: Any) -> str:
    return domain_hash("log", payload)


def idem_hash(version_id: str, parser_build_id: str) -> str:
    """Idempotency key: SHA-256(egca/idem/v1 + 0x00 + version_id + ":" + parser_build_id)."""
    return domain_hash("idem", f"{version_id}:{parser_build_id}")


def _taxonomy_version_safe() -> str:
    try:
        from stages.s5_normalise import taxonomy_version
        return taxonomy_version()
    except Exception:
        return ""


def _security_policy_hash(cfg) -> str:
    try:
        from app.scanner import YARA_RULES
        from stages.s2_verify.rules_engine import RULES
        rules = {k: list(v) for k, v in sorted(RULES.items())}
    except Exception:
        YARA_RULES, rules = "", {}
    return domain_hash("security", {
        "scan_enabled": bool(getattr(cfg, "scan_enabled", True)),
        "injection": getattr(cfg, "injection", {}) or {},
        "limits": {k: getattr(cfg, k, None) for k in (
            "max_pages", "max_pixels", "max_pdf_objects", "max_file_size", "max_zip_entries",
            "max_compression_ratio", "tiny_font_max_pt", "contrast_min")},
        "yara": hashlib.sha256(YARA_RULES.encode()).hexdigest() if YARA_RULES else "",
        "rules": rules,
    })


def parser_build_id(cfg) -> str:
    """Domain hash of every config value that affects parsing output (P1-9).

    Used as the result-cache key component (cache read in Stage 1 / Stage 3
    pre-gate and cache write in Stage 5 use the SAME value).
    """
    return domain_hash("parser", {
        "pipeline": getattr(cfg, "pipeline_version", "1.0.0"),
        "rules": getattr(cfg, "rules_version", "1.0.0"),
        "dpi": getattr(cfg, "dpi", 150),
        "weights": dict(sorted((getattr(cfg, "weights", {}) or {}).items())),
        "thresholds": {
            "suspicious": getattr(cfg, "suspicious_score", 5.0),
            "review": getattr(cfg, "review_threshold", 2.0),
            "quarantine": getattr(cfg, "quarantine_threshold", 5.0),
        },
        "structure": {
            "layout": bool(getattr(cfg, "structure_layout_enabled", False)),
            "content_tree": bool(getattr(cfg, "structure_content_tree_enabled", False)),
            "proposer": bool(getattr(cfg, "structure_proposer_enabled", False)),
            "verdict_feed": bool(getattr(cfg, "structure_flags_feed_verdict", False)),
        },
        "taxonomy": _taxonomy_version_safe(),
        # ADR-046: the cache is read BEFORE scanning, so a result cached under a
        # weaker security policy must never be served under a stronger one
        "security": _security_policy_hash(cfg),
        "normalise": {
            "jd": bool(getattr(cfg, "normalise_jd_enabled", False)),
            "negative_pairs": sorted([sorted(p) for p in (getattr(cfg, "negative_pairs", []) or [])]),
        },
    })


def original_sha256(file_bytes: bytes) -> str:
    """Plain SHA-256 of file bytes (no domain tag, per spec 4.1 exception)."""
    return hashlib.sha256(file_bytes).hexdigest()
