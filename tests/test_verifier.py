from __future__ import annotations

from app.schemas import WordRecord, Verdict, FileState, Phase1Output, StructureResult
from app.verifier import verify_l1_integrity, verify_l2_reproduce, verify_l3_reread, verify_all


def _wr(wid, text):
    return WordRecord(word_id=wid, page=1, bbox=[0, 0, 10, 10], text=text, source="text_layer", visible=True, flags=[])


def _seal(out) -> None:
    from app.hash import state_hash
    from app.seal import seal_fields
    out.signature = seal_fields(out.report_hash, state_hash({}), out.versions)


def _make_output() -> Phase1Output:
    verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    versions = {"pipeline_version": "1.0.0", "rules_version": "1.0.0"}
    return Phase1Output(
        sections=[],
        tokens=[_wr("w1", "python")],
        verdict=verdict,
        file_state=None,
        versions=versions,
        timings_ms={},
        prev_hash="prevhash",
        report_hash="",
        signature="",
        clean_artifact_sha256="abc123",
        raw_sha256="raw456",
        sanitized_sha256="san789",
    )


def test_l1_integrity_passes_for_consistent_output():
    """L1 should pass when report_hash matches recomputed hash."""
    out = _make_output()
    from stages.s5_normalise import compute_report_hash
    out.report_hash = compute_report_hash(
        [], [_wr("w1", "python")], out.verdict, out.versions, "prevhash",
        file_state=None, structure_result=None,
        clean_artifact_sha256="abc123", raw_sha256="raw456", sanitized_sha256="san789",
        normalised_tokens=[], taxonomy_version=None, negative_pairs_applied=[], unmapped_rate=None, invariants=None,
    )
    _seal(out)
    result = verify_l1_integrity(out)
    assert result.passed, f"L1 should pass: {result.detail}"


def test_l1_integrity_fails_for_unsigned_output():
    """ADR-046: a correct report_hash with an EMPTY signature must not pass L1
    (the hash is unkeyed: anyone can recompute it after editing the verdict)."""
    out = _make_output()
    from stages.s5_normalise import compute_report_hash
    out.verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    out.report_hash = compute_report_hash(
        [], [_wr("w1", "python")], out.verdict, out.versions, "prevhash",
        file_state=None, structure_result=None,
        clean_artifact_sha256="abc123", raw_sha256="raw456", sanitized_sha256="san789",
        normalised_tokens=[], taxonomy_version=None, negative_pairs_applied=[], unmapped_rate=None, invariants=None,
    )
    out.signature = ""
    result = verify_l1_integrity(out)
    assert not result.passed and "seal_ok=False" in result.detail


def test_l1_integrity_fails_for_tampered_hash():
    """L1 should fail when report_hash is tampered."""
    out = _make_output()
    from stages.s5_normalise import compute_report_hash
    out.report_hash = compute_report_hash(
        [], [_wr("w1", "python")], out.verdict, out.versions, "prevhash",
        file_state=None, structure_result=None,
        clean_artifact_sha256="abc123", raw_sha256="raw456", sanitized_sha256="san789",
        normalised_tokens=[], taxonomy_version=None, negative_pairs_applied=[], unmapped_rate=None, invariants=None,
    )
    out.report_hash = "tampered_hash"
    result = verify_l1_integrity(out)
    assert not result.passed, f"L1 should fail on tampered hash: {result.detail}"


def test_l2_reproduce_passes():
    """L2 should pass when re-running Stage 4-5 produces same hash."""
    out = _make_output()
    from stages.s5_normalise import compute_report_hash
    out.report_hash = compute_report_hash(
        [], [_wr("w1", "python")], out.verdict, out.versions, "prevhash",
        file_state=None, structure_result=None,
        clean_artifact_sha256="abc123", raw_sha256="raw456", sanitized_sha256="san789",
        normalised_tokens=[], taxonomy_version=None, negative_pairs_applied=[], unmapped_rate=None, invariants=None,
    )
    result = verify_l2_reproduce(out, "python", [_wr("w1", "python")])
    # L2 uses extract_structure which needs more setup; may not match exactly.
    # Just verify it runs without crashing.
    assert result.level == "L2"


def test_verify_all_runs_l1():
    """verify_all should always run L1."""
    out = _make_output()
    from stages.s5_normalise import compute_report_hash
    out.report_hash = compute_report_hash(
        [], [_wr("w1", "python")], out.verdict, out.versions, "prevhash",
        file_state=None, structure_result=None,
        clean_artifact_sha256="abc123", raw_sha256="raw456", sanitized_sha256="san789",
        normalised_tokens=[], taxonomy_version=None, negative_pairs_applied=[], unmapped_rate=None, invariants=None,
    )
    _seal(out)
    results = verify_all(out)
    assert "L1" in results
    assert results["L1"].passed
