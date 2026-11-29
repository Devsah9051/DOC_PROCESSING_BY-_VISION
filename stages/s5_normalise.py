from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import yaml
from rapidfuzz import fuzz

from app.config import config
from app.db import cache_insert
from app.hash import norm_hash, state_hash
from app.seal import seal_fields
from app.schemas import (
    Phase1Output, WordRecord, FileState, StructureResult,
)


TAXONOMY_PATH = Path(__file__).resolve().parent.parent / "config" / "taxonomy.yaml"

# Provenance tags (Section 9.2)
PROV_STATED = "STATED"
PROV_NORMALIZED = "NORMALIZED"
PROV_PROPOSED_AGREED = "PROPOSED_AGREED"
PROV_INFERRED = "INFERRED"

# Status values (Section 9.2)
STATUS_PRESENT = "PRESENT"
STATUS_UNMAPPED = "UNMAPPED"
STATUS_NOT_ACCEPTED = "NOT_ACCEPTED"
STATUS_MISSING = "MISSING"

# Value units recognised by the value normaliser (Section 9.2)
UNIT_PATTERNS = [
    (re.compile(r"^(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b", re.I), "years"),
    (re.compile(r"^(\d+(?:\.\d+)?)\s*(?:months?|mos?)\b", re.I), "months"),
    (re.compile(r"^(\d+(?:\.\d+)?)\s*%\b", re.I), "percent"),
    (re.compile(r"^(\d+(?:\.\d+)?)\s*\$\b", re.I), "usd"),
    (re.compile(r"^(\d{4})\b"), "year"),
]


def load_taxonomy() -> dict:
    with open(TAXONOMY_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f).get("skills", {})


def _build_negative_pair_set(negative_pairs: list) -> set:
    """Build a set of frozenset pairs for O(1) negative-pair lookup."""
    pairs = set()
    for a, b in negative_pairs:
        pairs.add(frozenset((a.lower(), b.lower())))
    return pairs


def _is_negative_pair(canon_a: str, canon_b: str, neg_pairs: set) -> bool:
    return frozenset((canon_a.lower(), canon_b.lower())) in neg_pairs


def _canonicalize(text: str, taxonomy: dict, fuzzy_threshold: int) -> tuple:
    tl = text.lower()
    # Exact match on canonical or alias
    for canon, info in taxonomy.items():
        if tl == canon.lower():
            return canon, 1.0, PROV_STATED
        for alias in info.get("aliases", []):
            if tl == alias.lower():
                return canon, 1.0, PROV_STATED
    # Fuzzy match
    best_canon = None
    best_score = 0.0
    for canon, info in taxonomy.items():
        candidates = [canon] + info.get("aliases", [])
        for cand in candidates:
            s = fuzz.ratio(tl, cand.lower())
            if s > best_score:
                best_score = s
                best_canon = canon
    if best_canon and best_score >= fuzzy_threshold:
        return best_canon, best_score / 100.0, PROV_NORMALIZED
    return text, best_score / 100.0, PROV_INFERRED


def _normalise_value(text: str) -> Optional[dict]:
    """Value normaliser: extract numeric value + unit (Section 9.2)."""
    for pattern, unit in UNIT_PATTERNS:
        m = pattern.match(text.strip())
        if m:
            return {"value": float(m.group(1)), "unit": unit, "raw": text.strip()}
    # Try date parse
    for fmt in ("%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d", "%B %Y", "%b %Y"):
        try:
            parsed = datetime.strptime(text.strip(), fmt).date()
            return {"value": parsed.isoformat(), "unit": "date", "raw": text.strip()}
        except Exception:
            continue
    return None


def normalise_tokens(
    tokens: List[WordRecord],
    taxonomy: dict,
    track: str = "resume",
    neg_pairs: Optional[set] = None,
) -> List[dict]:
    """6.1 Dictionary + rapidfuzz alias => canonical skills. Keep word_ids.

    Adds provenance tags, status, relations, and negative-pair blocking.
    """
    if neg_pairs is None:
        neg_pairs = _build_negative_pair_set(config.negative_pairs)

    out = []
    seen = {}  # canonical -> index in out
    for t in tokens:
        if not t.text.strip():
            continue
        canon, conf, prov = _canonicalize(t.text, taxonomy, config.fuzzy_threshold)

        # Negative-pair block: skip if this canonical conflicts with an accepted one
        blocked = False
        for existing_canon in seen:
            if _is_negative_pair(canon, existing_canon, neg_pairs):
                blocked = True
                break
        if blocked:
            continue

        related = taxonomy.get(canon, {}).get("related", []) if canon in taxonomy else []
        key = canon

        # Value normalisation for JD track
        value_info = None
        if track == "job_description" and config.normalise_jd_enabled:
            value_info = _normalise_value(t.text)

        # Status: PRESENT if in taxonomy, UNMAPPED if not
        if canon in taxonomy:
            status = STATUS_PRESENT
        else:
            status = STATUS_UNMAPPED

        if key not in seen:
            seen[key] = {
                "skill": t.text,
                "canonical": canon,
                "confidence": round(conf, 3),
                "provenance": prov,
                "status": status,
                "related": related,
                "value": value_info,
                "word_ids": [],
            }
        seen[key]["word_ids"].append(t.word_id)

    out = list(seen.values())

    # Invariants: one canonical per token (dedup already done by 'seen')
    # Track unmapped rate
    total = len(out)
    unmapped = sum(1 for s in out if s["status"] == STATUS_UNMAPPED)
    unmapped_rate = round(unmapped / total, 3) if total > 0 else 0.0

    # Attach invariants to first skill (or as separate metadata)
    if out:
        out[0]["_invariants"] = {
            "one_canonical_per_token": True,
            "total_tokens": total,
            "unmapped_count": unmapped,
            "unmapped_rate": unmapped_rate,
        }

    return out


def _dump_item(item):
    if hasattr(item, "model_dump"):
        return item.model_dump()
    return item


def build_output(
    sections: list,
    tokens: List[WordRecord],
    verdict,
    versions: dict,
    timings_ms: dict,
    prev_hash: str,
    file_state: Optional[FileState] = None,
    structure_result: Optional[StructureResult] = None,
    clean_artifact_sha256: Optional[str] = None,
    raw_sha256: Optional[str] = None,
    sanitized_sha256: Optional[str] = None,
    normalised_tokens: Optional[List[dict]] = None,
    taxonomy_version: Optional[str] = None,
    negative_pairs_applied: Optional[List[List[str]]] = None,
    unmapped_rate: Optional[float] = None,
    invariants: Optional[dict] = None,
) -> Phase1Output:
    """6.2 Build Phase1Output with report_hash (stage5_root) and signature."""
    output = Phase1Output(
        sections=sections,
        tokens=tokens,
        verdict=verdict,
        file_state=file_state,
        versions=versions,
        timings_ms=timings_ms,
        prev_hash=prev_hash,
        report_hash="",
        signature="",
        clean_artifact_sha256=clean_artifact_sha256,
        raw_sha256=raw_sha256,
        sanitized_sha256=sanitized_sha256,
    )
    if structure_result:
        output.structure_record_root = structure_result.record_root
        output.structure_pii_ref = structure_result.pii_ref
        output.structure_labels = structure_result.labels
        output.structure_rule_flags = structure_result.rule_flags
        output.structure_manipulation_flags = [
            mf.model_dump() if hasattr(mf, "model_dump") else mf
            for mf in structure_result.manipulation_flags
        ]
        output.structure_date_intervals = [
            di.model_dump() if hasattr(di, "model_dump") else di
            for di in structure_result.date_intervals
        ]
        output.structure_conservation_ledger = structure_result.conservation_ledger
        output.structure_track = structure_result.track
        output.structure_proposer = structure_result.proposer
        if config.structure_content_tree_enabled:
            output.structure_content_tree = structure_result.content_tree

    # Stage 5 normalisation fields
    output.taxonomy_version = taxonomy_version or config.rules_version
    output.negative_pairs_applied = negative_pairs_applied or config.negative_pairs
    output.unmapped_rate = unmapped_rate
    output.invariants = invariants

    report_hash = compute_report_hash(
        sections=sections,
        tokens=tokens,
        verdict=verdict,
        versions=versions,
        prev_hash=prev_hash,
        file_state=file_state,
        structure_result=structure_result,
        clean_artifact_sha256=clean_artifact_sha256,
        raw_sha256=raw_sha256,
        sanitized_sha256=sanitized_sha256,
        normalised_tokens=normalised_tokens,
        taxonomy_version=output.taxonomy_version,
        negative_pairs_applied=output.negative_pairs_applied,
        unmapped_rate=output.unmapped_rate,
        invariants=output.invariants,
    )
    output.report_hash = report_hash
    fs_hash = state_hash(file_state.model_dump() if file_state else {})
    output.signature = seal_fields(report_hash, fs_hash, versions)
    return output


def compute_report_hash(
    sections: list,
    tokens: List[WordRecord],
    verdict,
    versions: dict,
    prev_hash: str,
    file_state: Optional[FileState] = None,
    structure_result: Optional[StructureResult] = None,
    clean_artifact_sha256: Optional[str] = None,
    raw_sha256: Optional[str] = None,
    sanitized_sha256: Optional[str] = None,
    normalised_tokens: Optional[List[dict]] = None,
    taxonomy_version: Optional[str] = None,
    negative_pairs_applied: Optional[List[List[str]]] = None,
    unmapped_rate: Optional[float] = None,
    invariants: Optional[dict] = None,
) -> str:
    """Compute stage5_root (report_hash) deterministically, excluding timings_ms.

    Includes ALL structure data and Stage 5 normalisation data so the seal
    attests to every piece of output data.
    """
    dump = {
        "sections": [_dump_item(s) for s in sections],
        "tokens": [_dump_item(t) for t in tokens],
        "verdict": verdict.model_dump(),
        "file_state": file_state.model_dump() if file_state else None,
        "versions": versions,
        "prev_hash": prev_hash,
        "clean_artifact_sha256": clean_artifact_sha256,
        "raw_sha256": raw_sha256,
        "sanitized_sha256": sanitized_sha256,
        "structure_record_root": structure_result.record_root if structure_result else None,
        "structure_pii_ref": structure_result.pii_ref if structure_result else None,
        "structure_labels": structure_result.labels if structure_result else [],
        "structure_rule_flags": structure_result.rule_flags if structure_result else [],
        "structure_manipulation_flags": [
            mf.model_dump() if hasattr(mf, "model_dump") else mf
            for mf in structure_result.manipulation_flags
        ]
        if structure_result
        else [],
        "structure_date_intervals": [
            di.model_dump() if hasattr(di, "model_dump") else di
            for di in structure_result.date_intervals
        ]
        if structure_result
        else [],
        "structure_conservation_ledger": (
            structure_result.conservation_ledger if structure_result else []
        ),
        "structure_track": structure_result.track if structure_result else None,
        "structure_proposer": structure_result.proposer if structure_result else None,
        # Stage 5 normalisation fields (attested in seal)
        "normalised_tokens": normalised_tokens or [],
        "taxonomy_version": taxonomy_version,
        "negative_pairs_applied": negative_pairs_applied or [],
        "unmapped_rate": unmapped_rate,
        "invariants": invariants,
    }
    return norm_hash(dump)


def write_cache(sha256: str, output: Phase1Output):
    cache_insert(
        sha256,
        output.versions.get("pipeline_version", config.pipeline_version),
        output.versions.get("rules_version", config.rules_version),
        output.model_dump_json(),
    )
