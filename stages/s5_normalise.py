from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

import yaml
from rapidfuzz import fuzz

from app.config import config
from app.db import cache_insert
from app.hash import norm_hash, state_hash, parser_build_id
from app.seal import seal_fields, seals_key_id, seals_since, signer_key_id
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


_TAX_CACHE: dict = {}


def _cached(kind: str, path: Path, build):
    """(path, mtime, size)-keyed cache: the 2.x taxonomy is ~360 skills and
    yaml.safe_load of it costs ~0.2 s; it was parsed 4-5 times per upload."""
    try:
        st = path.stat()
        key = (kind, str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return build()
    if key not in _TAX_CACHE:
        if len(_TAX_CACHE) > 16:
            _TAX_CACHE.clear()
        _TAX_CACHE[key] = build()
    return _TAX_CACHE[key]


def taxonomy_version(path: Path = None) -> str:
    """Independent taxonomy version (ADR-040): the `version:` key of
    config/taxonomy.yaml, else the first 12 hex of the file's sha256."""
    path = path or TAXONOMY_PATH
    return _cached("version", path, lambda: _taxonomy_version_uncached(path))


def _taxonomy_version_uncached(path: Path) -> str:
    import hashlib
    raw = path.read_bytes()
    try:
        data = yaml.safe_load(raw) or {}
        v = data.get("version") if isinstance(data, dict) else None
        if v:
            return str(v)
    except Exception:
        pass
    return hashlib.sha256(raw).hexdigest()[:12]


def raw_roles(structure_result) -> List[dict]:
    """Roles are NOT normalised (no role taxonomy, ADR-040 option b): the Stage 4
    raw value is kept verbatim with status UNMAPPED and its word ids."""
    tree = getattr(structure_result, "content_tree", None) if structure_result else None
    out: List[dict] = []
    for etype in ("experience", "projects"):
        for i, entry in enumerate((tree or {}).get(etype) or []):
            role = entry.get("role")
            if not role:
                continue
            out.append({
                "raw": role,
                "status": STATUS_UNMAPPED,
                "entry_type": etype,
                "entry_index": i,
                "provenance": (entry.get("field_provenance") or {}).get("role"),
                "word_ids": list((entry.get("field_refs") or {}).get("role") or []),
            })
    return out


def load_taxonomy() -> dict:
    def _load():
        with open(TAXONOMY_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f).get("skills", {})
    # callers only read it; a shared dict also keeps the _canonicalize index warm
    return _cached("skills", TAXONOMY_PATH, _load)


def _build_negative_pair_set(negative_pairs: list) -> set:
    """Build a set of frozenset pairs for O(1) negative-pair lookup."""
    pairs = set()
    for a, b in negative_pairs:
        pairs.add(frozenset((a.lower(), b.lower())))
    return pairs


def _is_negative_pair(canon_a: str, canon_b: str, neg_pairs: set) -> bool:
    return frozenset((canon_a.lower(), canon_b.lower())) in neg_pairs


_TAX_INDEX: dict = {}
FUZZY_MIN_LEN = 4   # ADR-046: fuzzy matching of 1-3 char tokens is noise ("C#" ~ "c", "AR" ~ "r")


def _taxonomy_index(taxonomy: dict):
    """(exact alias -> canonical, [(alias, canonical)]) built once per taxonomy."""
    key = id(taxonomy)
    hit = _TAX_INDEX.get(key)
    if hit is not None and hit[0] is taxonomy:
        return hit[1], hit[2]
    exact: dict = {}
    pairs: list = []
    for canon, info in taxonomy.items():
        for cand in [canon] + list((info or {}).get("aliases", []) or []):
            cl = str(cand).lower()
            exact.setdefault(cl, canon)
            pairs.append((cl, canon))
    _TAX_INDEX.clear()
    _TAX_INDEX[key] = (taxonomy, exact, pairs)
    return exact, pairs


def _canonicalize(text: str, taxonomy: dict, fuzzy_threshold: int) -> tuple:
    import re as _re
    tl = _re.sub(r"\s+", " ", text.strip().lower())
    exact, pairs = _taxonomy_index(taxonomy)
    # Exact match on canonical or alias (O(1); was a linear scan per token)
    canon = exact.get(tl) or exact.get(tl.strip(".,;:()"))
    if canon:
        return canon, 1.0, PROV_STATED
    if len(tl) < FUZZY_MIN_LEN or not pairs:
        return text, 0.0, PROV_INFERRED
    from rapidfuzz import process
    best = process.extractOne(tl, [p[0] for p in pairs], scorer=fuzz.ratio)
    if best is None:
        return text, 0.0, PROV_INFERRED
    alias, score, idx = best
    best_canon = pairs[idx][1]
    if score >= fuzzy_threshold:
        return best_canon, score / 100.0, PROV_NORMALIZED
    return text, score / 100.0, PROV_INFERRED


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

        # P0-6a: negative pairs never suppress a STATED skill; they only block
        # a FUZZY merge across the pair (e.g. "javas" must not merge into
        # "java" when "javascript" is stated, nor "java" into "javascript").
        neg_blocked = False
        if prov == PROV_NORMALIZED:
            if _is_negative_pair(canon, t.text.strip(), neg_pairs) or any(
                _is_negative_pair(canon, existing, neg_pairs) for existing in seen
            ):
                neg_blocked = True
                canon, prov = t.text.strip(), PROV_INFERRED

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
            if neg_blocked:
                seen[key]["negative_pair_blocked"] = True
        for wid in (getattr(t, "word_ids", None) or [t.word_id]):
            if wid and wid not in seen[key]["word_ids"]:
                seen[key]["word_ids"].append(wid)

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


class SkillCandidate:
    """A skill phrase taken from the skills section / content tree, with the
    word ids of the words it was read from."""
    __slots__ = ("text", "word_id", "word_ids")

    def __init__(self, text: str, word_ids: list):
        self.text = text
        self.word_ids = list(word_ids)
        self.word_id = self.word_ids[0] if self.word_ids else ""


_PUNCT = ".,;:|()[]{}\"'•●◦▪*·"


def _norm_word(t: str) -> str:
    return t.strip().strip(_PUNCT).lower()


_FALLBACK_STOP = frozenset("""
office content research training sales quality production inspection administration admin administrative
communication leadership teamwork creativity organization organizational flexibility innovation strategy strategic
operations finance financial financials accounting accounts budget budgets budgeting reporting reports filing
documentation testing coaching mentor mentoring teaching instruction supervision supervisor supervising
maintenance repairs repair repairing safety scheduling logistics distribution transportation freight shipping
receiving inventory purchasing buying sourcing marketing advertising retail selling consulting consultancy pricing
negotiation negotiating cloud network server servers database databases analytics visualization statistics
regression programming coding embedded electrical mechanical electronics construction automation calibration
estimation estimating lab laboratory billing billings invoices claims audit audits taxes payroll benefits
compensation recruiting hiring staffing personnel insurance credit banking investment investments compliance
written verbal presentations presenting english spanish french german hindi arabic chinese bangla mandarin bengali
forecasting dashboards dashboarding events branding costing drafting closing year-end month-end
""".split())


def skill_candidates(structure_result, words, taxonomy: dict) -> List[SkillCandidate]:
    """P0-6b: skills come from the skills section / content tree (plus
    experience/project technologies), not from every word of the document.

    Falls back to dictionary (exact canonical/alias) hits among the clean words
    when the document has no skills section or content tree.
    """
    by_id = {w.word_id: w for w in (words or [])}
    phrases: List[str] = []
    scope_ids: List[str] = []

    tree = getattr(structure_result, "content_tree", None) if structure_result else None
    sections = getattr(structure_result, "sections", []) if structure_result else []
    skills_secs = [s for s in sections if getattr(s, "name", "") == "skills"]
    for sec in skills_secs:
        scope_ids.extend(sec.word_ids)

    if tree:
        for cat in tree.get("skills", []) or []:
            phrases.extend(cat.get("items", []) or [])
        for key in ("experience", "projects"):
            for entry in tree.get(key, []) or []:
                phrases.extend(entry.get("technologies", []) or [])
    if not phrases and skills_secs:
        import re as _re
        for sec in skills_secs:
            lines = [l.strip() for l in sec.text.split("\n") if l.strip()]
            if lines and sec.heading_line_id is not None:
                lines = lines[1:]
            for line in lines:
                line = line.split(":", 1)[-1] if ":" in line[:32] else line
                phrases.extend(p for p in _re.split(r"[,;|•◦▪]+", line) if p.strip())

    if phrases:
        scope = [by_id[i] for i in scope_ids if i in by_id] or list(words or [])
        used: set = set()
        out: List[SkillCandidate] = []
        seen_text: set = set()
        for ph in phrases:
            ph = ph.strip().strip(_PUNCT).strip()
            if not ph or ph.lower() in seen_text:
                continue
            seen_text.add(ph.lower())
            parts = [_norm_word(x) for x in ph.split() if _norm_word(x)]
            ids: List[str] = []
            for part in parts:
                for w in scope:
                    if w.word_id not in used and _norm_word(w.text) == part:
                        ids.append(w.word_id)
                        used.add(w.word_id)
                        break
            out.append(SkillCandidate(ph, ids))
        return out

    # Fallback: exact dictionary hits only (no fuzzy noise from prose words).
    # ADR-046: never 1-2 letter aliases or everyday words ("go", "office",
    # "content", "sales", "training" ...) - every word of the document is tried.
    vocab = set()
    for canon, info in taxonomy.items():
        for a in [canon] + list(info.get("aliases", []) or []):
            al = a.lower()
            if len(al) >= 3 and " " not in al and al not in _FALLBACK_STOP:
                vocab.add(al)
    return [
        SkillCandidate(_norm_word(w.text), [w.word_id])
        for w in (words or [])
        if _norm_word(w.text) in vocab
    ]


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
    as_of: Optional[str] = None,
    confidence_model: Optional[str] = None,
    normalised_roles: Optional[List[dict]] = None,
    stage2_parse_status: Optional[str] = None,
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
        output.structure_content_tree = getattr(structure_result, "content_tree", None)

    # Stage 5 normalisation fields
    output.taxonomy_version = taxonomy_version or config.rules_version
    output.negative_pairs_applied = negative_pairs_applied or config.negative_pairs
    output.unmapped_rate = unmapped_rate
    output.invariants = invariants
    output.normalised_tokens = list(normalised_tokens or [])
    attest = None
    if seals_key_id(versions):  # pipeline_version >= 1.2.0 (ADR-040)
        output.as_of = as_of
        output.seal_key_id = signer_key_id()
        output.confidence_model = confidence_model
        output.normalised_roles = list(normalised_roles or [])
        if seals_since(versions, (1, 3, 0)):  # ADR-041
            output.stage2_parse_status = stage2_parse_status
        if seals_since(versions, (1, 4, 0)) and structure_result is not None:  # ADR-043
            output.structure_blocks = getattr(structure_result, "blocks", None)
        attest = attest_fields(output)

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
        attest=attest,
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
    attest: Optional[dict] = None,
) -> str:
    """Compute stage5_root (report_hash) deterministically, excluding timings_ms.

    attest (pipeline_version >= 1.2.0): as_of, seal_key_id, confidence_model,
    normalised_roles. Omitted for older rows so they keep their recipe.

    Stage 4 DateInterval / ManipulationFlag are canonical dicts from 1.2.0 on;
    older rows were hashed over the dataclass repr and are recomputed that way.

    Includes ALL structure data and Stage 5 normalisation data so the seal
    attests to every piece of output data.
    """
    legacy = not seals_key_id(versions)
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
        "structure_manipulation_flags": _struct_items(
            structure_result.manipulation_flags, "manipulation_flag", legacy)
        if structure_result
        else [],
        "structure_date_intervals": _struct_items(
            structure_result.date_intervals, "date_interval", legacy)
        if structure_result
        else [],
        "structure_conservation_ledger": (
            structure_result.conservation_ledger if structure_result else []
        ),
        "structure_track": structure_result.track if structure_result else None,
        "structure_proposer": structure_result.proposer if structure_result else None,
        # ADR-048: hashed when PRESENT (Stage 4 builds it only with the flag on),
        # not by the verifier's current config: toggling the flag broke the
        # seal of earlier outputs (or left a present tree unsigned)
        "structure_content_tree": (
            getattr(structure_result, "content_tree", None) if structure_result is not None else None
        ),
        # Stage 5 normalisation fields (attested in seal)
        "normalised_tokens": normalised_tokens or [],
        "taxonomy_version": taxonomy_version,
        "negative_pairs_applied": negative_pairs_applied or [],
        "unmapped_rate": unmapped_rate,
        "invariants": invariants,
    }
    if attest is not None:
        dump.update(attest)
    return norm_hash(dump)


def _struct_items(items, kind: str, legacy: bool) -> list:
    """Canonical form of Stage 4 date intervals / manipulation flags.

    1.2.0+: plain dicts (dataclass or pydantic or dict -> dict).
    < 1.2.0: the Stage 4 dataclass object itself, so norm_hash's default=str
    reproduces the repr those rows were sealed with (stored dicts are turned
    back into the dataclass first)."""
    import dataclasses as _dc
    from stages import s4_structure as _s4
    cls = _s4.DateInterval if kind == "date_interval" else _s4.ManipulationFlag
    names = [f.name for f in _dc.fields(cls)]
    out = []
    for x in items or []:
        if _dc.is_dataclass(x):
            d = _dc.asdict(x)
        elif hasattr(x, "model_dump"):
            d = x.model_dump()
        else:
            d = dict(x)
        if legacy:
            out.append(cls(**{k: d.get(k) for k in names if k in d}))
        else:
            out.append({k: d.get(k) for k in names})
    return out


# Fields added in pipeline_version 1.2.0 (ADR-040) / 1.3.0 (ADR-041);
# attested in report_hash only for rows of that version or later.
ATTEST_FIELDS_V12 = ("as_of", "seal_key_id", "confidence_model", "normalised_roles")
ATTEST_FIELDS_V13 = ("stage2_parse_status",)
ATTEST_FIELDS_V14 = ("structure_blocks",)
ATTEST_BY_VERSION = (((1, 2, 0), ATTEST_FIELDS_V12), ((1, 3, 0), ATTEST_FIELDS_V13),
                     ((1, 4, 0), ATTEST_FIELDS_V14))


def attest_fields(output) -> dict:
    out = {}
    for since, names in ATTEST_BY_VERSION:
        if seals_since(output.versions, since):
            out.update({k: getattr(output, k, None) for k in names})
    return out


def write_cache(sha256: str, output: Phase1Output):
    cache_insert(
        sha256,
        output.versions.get("pipeline_version", config.pipeline_version),
        output.versions.get("rules_version", config.rules_version),
        output.model_dump_json(),
        parser_build_id(config),
    )
