from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Optional

from app.config import config
from app.hash import norm_hash, state_hash
from app.seal import verify as verify_seal, seal_payload, public_key_b64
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
    )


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
    try:
        forms.add(norm_hash(output.model_dump(exclude={"signature", "report_hash", "timings_ms"})))
    except Exception:
        pass
    if is_legacy_output(output):
        try:
            d = output.model_dump()
            d["report_hash"] = ""
            d["signature"] = ""
            forms.add(hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest())
        except Exception:
            pass
    return forms


def verify_l1_integrity(output: Phase1Output, public_key: Optional[str] = None) -> VerifyResult:
    """L1 Integrity: recompute report_hash from the output and verify the
    Ed25519 seal over the signed JSON object {stage5_root, file_state_hash, versions}."""
    try:
        recomputed = recompute_report_hash(output)
        hash_ok = recomputed == output.report_hash
        if not hash_ok:
            hash_ok = output.report_hash in _early_exit_hashes(output)

        seal_ok = True
        if output.signature:
            pk = public_key or public_key_b64()
            fs_candidates = [state_hash(output.file_state.model_dump() if output.file_state else {})]
            if is_legacy_output(output):
                fs_candidates.append("")  # legacy early exits sealed an empty file_state hash
            seal_ok = any(
                verify_seal(seal_payload(output.report_hash, fs, output.versions), output.signature, pk)
                for fs in fs_candidates
            )

        passed = hash_ok and seal_ok
        return VerifyResult("L1", passed, f"hash_ok={hash_ok}, seal_ok={seal_ok}")
    except Exception as exc:
        return VerifyResult("L1", False, str(exc))


def verify_l2_reproduce(
    output: Phase1Output,
    clean_text: str,
    word_records,
    track: str = "resume",
    uploaded_at: Optional[float] = None,
    flag_records=None,
) -> VerifyResult:
    """L2 Reproduce: re-run Stages 4-5 on the stored clean text + clean words and
    rebuild the output with the real sections / tokens / normalised tokens /
    verdict / file state, then compare report_hash."""
    try:
        from app.pipeline import _word_records
        from stages.s4_structure import extract_structure
        from stages.s5_normalise import build_output, load_taxonomy, normalise_tokens, skill_candidates

        structure_result = extract_structure(
            clean_text, word_records, track=track, uploaded_at=uploaded_at, flag_records=flag_records,
        )
        taxonomy = load_taxonomy()
        skills = normalise_tokens(skill_candidates(structure_result, word_records, taxonomy), taxonomy, track=track)
        invariants = skills[0].pop("_invariants", None) if skills else None
        unmapped_rate = invariants.get("unmapped_rate") if invariants else None

        reproduced = build_output(
            sections=structure_result.sections,
            tokens=_word_records(word_records),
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
        )

        passed = reproduced.report_hash == output.report_hash
        detail = f"reproduced_hash={reproduced.report_hash[:16]}..., stored_hash={output.report_hash[:16]}..."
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
