from __future__ import annotations

from typing import Optional

from app.config import config
from app.hash import norm_hash, state_hash
from app.seal import verify as verify_seal
from app.schemas import Phase1Output, FileState, Verdict


class VerifyResult:
    """Result of a verification level."""
    def __init__(self, level: str, passed: bool, detail: str = ""):
        self.level = level
        self.passed = passed
        self.detail = detail


def verify_l1_integrity(output: Phase1Output) -> VerifyResult:
    """L1 Integrity: recompute record_root + report_hash from output, compare seal.

    Recomputes report_hash from the output's sections, tokens, verdict, etc.
    and compares with output.report_hash. Verifies the Ed25519 seal signature.
    """
    try:
        # Recompute report_hash (excluding signature, report_hash, timings_ms)
        recomputed = norm_hash({
            "sections": [s.model_dump() for s in output.sections],
            "tokens": [t.model_dump() for t in output.tokens],
            "verdict": output.verdict.model_dump(),
            "file_state": output.file_state.model_dump() if output.file_state else None,
            "versions": output.versions,
            "prev_hash": output.prev_hash,
            "clean_artifact_sha256": output.clean_artifact_sha256,
            "raw_sha256": output.raw_sha256,
            "sanitized_sha256": output.sanitized_sha256,
            "structure_record_root": output.structure_record_root,
            "structure_pii_ref": output.structure_pii_ref,
            "structure_labels": output.structure_labels,
            "structure_rule_flags": output.structure_rule_flags,
            "structure_manipulation_flags": output.structure_manipulation_flags,
            "structure_date_intervals": output.structure_date_intervals,
            "structure_conservation_ledger": output.structure_conservation_ledger,
            "structure_track": output.structure_track,
            "structure_proposer": output.structure_proposer,
            "normalised_tokens": [],
            "taxonomy_version": output.taxonomy_version,
            "negative_pairs_applied": output.negative_pairs_applied,
            "unmapped_rate": output.unmapped_rate,
            "invariants": output.invariants,
        })

        hash_ok = recomputed == output.report_hash

        # Verify seal signature (only when signature is present)
        seal_ok = True
        if output.signature:
            fs_hash = state_hash(output.file_state.model_dump() if output.file_state else {})
            seal_ok = verify_seal(
                output.report_hash,
                output.signature,
                "",  # public key - would be passed in production
            )

        passed = hash_ok and seal_ok
        detail = f"hash_ok={hash_ok}, seal_ok={seal_ok}"
        return VerifyResult("L1", passed, detail)
    except Exception as exc:
        return VerifyResult("L1", False, str(exc))


def verify_l2_reproduce(
    output: Phase1Output,
    clean_text: str,
    word_records,
    track: str = "resume",
    uploaded_at: Optional[float] = None,
) -> VerifyResult:
    """L2 Reproduce: re-run Stages 4-5 on stored data, compare report_hash."""
    try:
        from stages.s4_structure import extract_structure
        from stages.s5_normalise import build_output

        # Re-run Stage 4 structure
        structure_result = extract_structure(clean_text, word_records, track=track, uploaded_at=uploaded_at)

        # Re-run Stage 5 build_output
        verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
        versions = output.versions or {"pipeline_version": "1.0.0", "rules_version": "1.0.0"}
        reproduced = build_output(
            sections=[],
            tokens=[],
            verdict=verdict,
            versions=versions,
            timings_ms={},
            prev_hash=output.prev_hash,
            file_state=output.file_state,
            structure_result=structure_result,
            clean_artifact_sha256=output.clean_artifact_sha256,
            raw_sha256=output.raw_sha256,
            sanitized_sha256=output.sanitized_sha256,
        )

        passed = reproduced.report_hash == output.report_hash
        detail = f"reproduced_hash={reproduced.report_hash[:16]}..., stored_hash={output.report_hash[:16]}..."
        return VerifyResult("L2", passed, detail)
    except Exception as exc:
        return VerifyResult("L2", False, str(exc))


def verify_l3_reread(
    output: Phase1Output,
    file_bytes: bytes,
) -> VerifyResult:
    """L3 Re-read: re-run Stage 2 verify on original bytes, compare block hashes."""
    try:
        # Stage 2 verify is read-only on original bytes
        from stages.s2_verify import verify_pages
        import pymupdf

        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        try:
            page_reports, flags, matched, ocr_only, clean_text, verdict, block_records, parse_status, clean_artifact_sha256 = verify_pages(
                doc, output.raw_sha256 or "", config
            )
        finally:
            doc.close()

        # Compare clean_artifact_sha256
        passed = clean_artifact_sha256 == output.clean_artifact_sha256
        detail = f"recomputed_ca={clean_artifact_sha256}, stored_ca={output.clean_artifact_sha256}"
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
) -> dict:
    """Run all applicable verification levels. Returns dict of level -> VerifyResult."""
    results = {}

    # L1 always runs
    results["L1"] = verify_l1_integrity(output)

    # L2 requires clean_text + word_records
    if clean_text is not None and word_records is not None:
        results["L2"] = verify_l2_reproduce(output, clean_text, word_records, track, uploaded_at)

    # L3 requires file_bytes (PDF only)
    if file_bytes is not None:
        results["L3"] = verify_l3_reread(output, file_bytes)

    return results
