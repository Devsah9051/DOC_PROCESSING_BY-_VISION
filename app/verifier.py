from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Optional

from app.config import config
from app.hash import norm_hash, state_hash
from app.seal import verify as verify_seal, seal_payload, public_key_b64, key_id_for, seals_key_id
from app.schemas import Phase1Output


class VerifyResult:
    """Result of a verification level."""
    def __init__(self, level: str, passed: bool, detail: str = ""):
        self.level = level
        self.passed = passed
        self.detail = detail

    def to_dict(self) -> dict:
        return {"level": self.level, "passed": self.passed, "detail": self.detail}


def _structure_view(output: Phase1Output):
    """Rebuild the structure inputs of compute_report_hash from a stored output."""
    return SimpleNamespace(
        record_root=output.structure_record_root,
        pii_ref=output.structure_pii_ref,
        labels=output.structure_labels,
        rule_flags=output.structure_rule_flags,
        manipulation_flags=output.structure_manipulation_flags,
        date_intervals=output.structure_date_intervals,
        conservation_ledger=output.structure_conservation_ledger,
        track=output.structure_track,
        proposer=output.structure_proposer,
        content_tree=output.structure_content_tree,
    )


def recompute_report_hash(output: Phase1Output) -> str:
    """Recompute stage5_root with the SAME function Stage 5 uses (single source
    of truth), from the real stored fields incl. normalised_tokens (P0-7)."""
    from stages.s5_normalise import compute_report_hash

    return compute_report_hash(
        sections=output.sections,
        tokens=output.tokens,
        verdict=output.verdict,
        versions=output.versions,
        prev_hash=output.prev_hash,
        file_state=output.file_state,
        structure_result=_structure_view(output),
        clean_artifact_sha256=output.clean_artifact_sha256,
        raw_sha256=output.raw_sha256,
        sanitized_sha256=output.sanitized_sha256,
        normalised_tokens=output.normalised_tokens,
        taxonomy_version=output.taxonomy_version,
        negative_pairs_applied=output.negative_pairs_applied,
        unmapped_rate=output.unmapped_rate,
        invariants=output.invariants,
        attest=_attest_for(output),
    )


def _attest_for(output: Phase1Output):
    """1.2.0+ rows attest as_of / seal_key_id / confidence_model / roles."""
    if not seals_key_id(output.versions):
        return None
    from stages.s5_normalise import attest_fields
    return attest_fields(output)


# Fields that did not exist before pipeline_version 1.2.0: excluded when
# recomputing an older row's early-exit hash so it keeps its recipe.
V12_FIELDS = {"as_of", "seal_key_id", "confidence_model", "normalised_roles"}
V13_FIELDS = {"stage2_parse_status"}  # ADR-041
V14_FIELDS = {"structure_blocks"}     # ADR-043


def _fields_newer_than(output) -> set:
    from app.seal import seals_since
    excl = set()
    if not seals_since(output.versions, (1, 2, 0)):
        excl |= V12_FIELDS
    if not seals_since(output.versions, (1, 3, 0)):
        excl |= V13_FIELDS
    if not seals_since(output.versions, (1, 4, 0)):
        excl |= V14_FIELDS
    return excl


# Outputs sealed by pipeline_version < 1.1.0 used legacy early-exit recipes
# (plain sha256 over the JSON dump, seal with an empty file_state hash).
CANONICAL_SEAL_SINCE = (1, 1, 0)


def _version_tuple(v) -> tuple:
    parts = []
    for p in str(v or "0").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple((parts + [0, 0, 0])[:3])


def is_legacy_output(output: Phase1Output) -> bool:
    return _version_tuple((output.versions or {}).get("pipeline_version")) < CANONICAL_SEAL_SINCE


def _early_exit_hashes(output: Phase1Output) -> set:
    """Hash forms accepted for early-exit (QUARANTINE/FAILED/lifecycle) outputs.

    Canonical (>= 1.1.0): norm_hash(model_dump minus signature/report_hash/
    timings_ms). The legacy sha256-over-JSON form is accepted ONLY for rows
    sealed by an older pipeline_version, so old rows keep verifying."""
    import json
    forms = set()
    exclude = {"signature", "report_hash", "timings_ms"} | _fields_newer_than(output)
    try:
        forms.add(norm_hash(output.model_dump(exclude=exclude)))
    except Exception:
        pass
    if is_legacy_output(output):
        try:
            d = output.model_dump(exclude=V12_FIELDS | V13_FIELDS | V14_FIELDS)
            d["report_hash"] = ""
            d["signature"] = ""
            forms.add(hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest())
        except Exception:
            pass
    return forms


def verify_l1_integrity(output: Phase1Output, public_key: Optional[str] = None) -> VerifyResult:
    """L1 Integrity (ADR-040): recompute report_hash from the output and verify
    the Ed25519 signature over {stage5_root, file_state_hash, versions[, key_id]}.

    L1 cannot recompute record_root (the output does not carry the Stage 4
    lines); record_root is attested indirectly through report_hash.
    The verification key is `public_key`, else SEAL_PUBLIC_KEY, else derived.
    1.2.0+ rows must carry seal_key_id == key_id(public key); older rows were
    signed without a key id and verify without it."""
    try:
        recomputed = recompute_report_hash(output)
        hash_ok = recomputed == output.report_hash
        if not hash_ok:
            hash_ok = output.report_hash in _early_exit_hashes(output)

        # ADR-046: an EMPTY signature used to leave seal_ok=True, so anyone could
        # flip verdict.status, recompute the (unkeyed) report_hash, blank the
        # signature and pass L1. Every pipeline_version seals its output; an
        # unsigned row is never trusted (its claimed version is unsigned too).
        seal_ok = False
        key_ok = True
        if output.signature:
            pk = public_key or public_key_b64()
            key_id = None
            if seals_key_id(output.versions):
                key_id = output.seal_key_id
                key_ok = bool(key_id) and key_id == key_id_for(pk)
            fs_candidates = [state_hash(output.file_state.model_dump() if output.file_state else {})]
            if is_legacy_output(output):
                fs_candidates.append("")  # legacy early exits sealed an empty file_state hash
            seal_ok = key_ok and any(
                verify_seal(seal_payload(output.report_hash, fs, output.versions, key_id), output.signature, pk)
                for fs in fs_candidates
            )

        passed = hash_ok and seal_ok
        return VerifyResult("L1", passed, f"hash_ok={hash_ok}, seal_ok={seal_ok}, key_ok={key_ok}")
    except Exception as exc:
        return VerifyResult("L1", False, str(exc))


def clean_inputs_from_output(output: Phase1Output):
    """Rebuild Stage 4 inputs OFFLINE from a stored output (ADR-040):
    clean words = output.tokens; clean_text = tokens grouped into lines in
    reading order (same function Stage 2 uses for clean_text)."""
    from types import SimpleNamespace as NS
    from stages.s2_verify.verdict_engine import MatchedWord, _reading_order_text
    words = []
    mw = []
    for t in output.tokens:
        rec = NS(word_id=t.word_id, page=t.page, bbox=list(t.bbox), text=t.text,
                 source=getattr(t, "source", "text_layer"), visible=bool(getattr(t, "visible", True)),
                 flags=list(getattr(t, "flags", []) or []), classification="CORROBORATED",
                 size=getattr(t, "size", None), bold=getattr(t, "bold", None),
                 color=getattr(t, "color", None), font=getattr(t, "font", None))
        words.append(rec)
        mw.append(MatchedWord(t.word_id, t.page, tuple(t.bbox), t.text, rec.source, True,
                              rec.flags, "CORROBORATED", size=rec.size, bold=rec.bold,
                              color=rec.color, font=rec.font))
    return _reading_order_text(mw) if mw else "", words


def flag_records_from_output(output: Phase1Output):
    """Pseudo word records that reproduce the stored M1-M5 flags (their source
    words may be excluded from clean words, so they are not in output.tokens)."""
    import re
    from types import SimpleNamespace as NS
    out = []
    for mf in output.structure_manipulation_flags or []:
        d = mf.model_dump() if hasattr(mf, "model_dump") else dict(mf)
        m = re.match(r"Word '(.*)' .* \((.+)\)$", d.get("evidence", ""))
        if not m:
            continue
        out.append(NS(word_id=(d.get("word_ids") or [""])[0], page=0, bbox=list(d.get("bbox") or [0, 0, 0, 0]),
                      text=m.group(1), source="text_layer", visible=False, flags=[m.group(2)],
                      classification=None, size=None, bold=None, color=None, font=None))
    return out


def provenance_check(output: Phase1Output) -> list:
    """Every content-tree entry word_id exists in output.tokens; every span
    bbox equals the rounded union of its tokens' bboxes on that page; span
    pages match the tokens' pages. Returns a list of problems."""
    from stages.s4_structure import spans_for
    tree = output.structure_content_tree or {}
    by_id = {t.word_id: t for t in output.tokens}
    problems = []
    for etype in ("experience", "projects", "education", "certifications"):
        for i, entry in enumerate(tree.get(etype) or []):
            ids = entry.get("word_ids")
            if ids is None:
                continue  # pre-1.2 tree: no provenance to check
            missing = [x for x in ids if x not in by_id]
            if missing:
                problems.append(f"{etype}[{i}]: unknown word_ids {missing[:3]}")
                continue
            expected = spans_for(ids, by_id)
            if (entry.get("spans") or []) != expected:
                problems.append(f"{etype}[{i}]: spans/bbox do not match tokens")
            if expected and entry.get("page") != expected[0]["page"]:
                problems.append(f"{etype}[{i}]: page does not match tokens")
    return problems


def verify_l2_reproduce(
    output: Phase1Output,
    clean_text: Optional[str] = None,
    word_records=None,
    track: Optional[str] = None,
    uploaded_at: Optional[float] = None,
    flag_records=None,
) -> VerifyResult:
    """L2 Reproduce (ADR-040): re-run Stages 4-5 and compare report_hash, plus
    the provenance check. Runs OFFLINE from a stored output when clean_text /
    word_records are not given: inputs are rebuilt from output.tokens, the
    as_of date is output.as_of (never the current date)."""
    try:
        from app.pipeline import _word_records
        from stages.s4_structure import extract_structure
        from stages.s5_normalise import (
            build_output, load_taxonomy, normalise_tokens, skill_candidates, raw_roles,
        )

        offline = clean_text is None or word_records is None
        if offline:
            clean_text, word_records = clean_inputs_from_output(output)
            if flag_records is None:
                flag_records = list(word_records) + flag_records_from_output(output)
        track = track or output.structure_track or "resume"
        structure_result = extract_structure(
            clean_text, word_records, track=track, uploaded_at=uploaded_at,
            flag_records=flag_records, as_of=output.as_of,
        )
        taxonomy = load_taxonomy()
        skills = normalise_tokens(skill_candidates(structure_result, word_records, taxonomy), taxonomy, track=track)
        invariants = skills[0].pop("_invariants", None) if skills else None
        unmapped_rate = invariants.get("unmapped_rate") if invariants else None

        reproduced = build_output(
            sections=structure_result.sections,
            tokens=_word_records(word_records) if not offline else output.tokens,
            verdict=output.verdict,
            versions=output.versions,
            timings_ms={},
            prev_hash=output.prev_hash,
            file_state=output.file_state,
            structure_result=structure_result,
            clean_artifact_sha256=output.clean_artifact_sha256,
            raw_sha256=output.raw_sha256,
            sanitized_sha256=output.sanitized_sha256,
            normalised_tokens=skills,
            taxonomy_version=output.taxonomy_version,
            negative_pairs_applied=output.negative_pairs_applied,
            unmapped_rate=unmapped_rate,
            invariants=invariants,
            as_of=output.as_of,
            confidence_model=output.confidence_model,
            normalised_roles=raw_roles(structure_result),
            stage2_parse_status=output.stage2_parse_status,
        )

        hash_ok = reproduced.report_hash == output.report_hash
        problems = provenance_check(output)
        passed = hash_ok and not problems
        detail = (f"offline={offline}, hash_ok={hash_ok}, reproduced_hash={reproduced.report_hash[:16]}..., "
                  f"stored_hash={output.report_hash[:16]}..., provenance_problems={problems[:3]}")
        return VerifyResult("L2", passed, detail)
    except Exception as exc:
        return VerifyResult("L2", False, str(exc))


def verify_l3_reread(
    output: Phase1Output,
    file_bytes: bytes,
    sanitized_bytes: Optional[bytes] = None,
) -> VerifyResult:
    """L3 Re-read: re-run Stage 2 verify and compare clean_artifact_sha256.

    When CDR was applied Stage 2 read the sanitized bytes, so L3 re-reads those
    (verified against output.sanitized_sha256) rather than the original upload.
    """
    try:
        from stages.s2_verify import verify_pages
        import pymupdf

        source = file_bytes
        source_name = "raw"
        if (
            sanitized_bytes
            and output.sanitized_sha256
            and output.sanitized_sha256 != output.raw_sha256
            and hashlib.sha256(sanitized_bytes).hexdigest() == output.sanitized_sha256
        ):
            source = sanitized_bytes
            source_name = "sanitized"

        doc = pymupdf.open(stream=source, filetype="pdf")
        try:
            (_pr, _flags, _matched, _ocr_only, _clean_text, _verdict, _blocks, _ps,
             clean_artifact_sha256) = verify_pages(doc, output.raw_sha256 or "", config)
        finally:
            doc.close()

        passed = clean_artifact_sha256 == output.clean_artifact_sha256
        detail = f"source={source_name}, recomputed_ca={clean_artifact_sha256}, stored_ca={output.clean_artifact_sha256}"
        return VerifyResult("L3", passed, detail)
    except Exception as exc:
        return VerifyResult("L3", False, str(exc))


def verify_all(
    output: Phase1Output,
    file_bytes: Optional[bytes] = None,
    clean_text: Optional[str] = None,
    word_records=None,
    track: str = "resume",
    uploaded_at: Optional[float] = None,
    flag_records=None,
    sanitized_bytes: Optional[bytes] = None,
) -> dict:
    """Run all applicable verification levels. Returns dict of level -> VerifyResult."""
    results = {}

    # L1 always runs
    results["L1"] = verify_l1_integrity(output)

    # L2 requires clean_text + word_records
    if clean_text is not None and word_records is not None:
        results["L2"] = verify_l2_reproduce(output, clean_text, word_records, track, uploaded_at, flag_records)

    # L3 requires PDF bytes (Stage 2 only runs on PDFs)
    if file_bytes is not None and file_bytes[:5] == b"%PDF-":
        results["L3"] = verify_l3_reread(output, file_bytes, sanitized_bytes)

    return results
