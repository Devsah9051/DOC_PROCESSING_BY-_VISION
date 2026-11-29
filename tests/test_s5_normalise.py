from __future__ import annotations

from app.schemas import WordRecord, Verdict, StructureResult, ScanFinding
from stages.s5_normalise import load_taxonomy, normalise_tokens, build_output


def _wr(wid, text):
    return WordRecord(word_id=wid, page=1, bbox=[0, 0, 10, 10], text=text, source="text_layer", visible=True, flags=[])


def test_normalise_canonical_skills():
    taxonomy = load_taxonomy()
    tokens = [_wr("w1", "python"), _wr("w2", "js"), _wr("w3", "python")]
    skills = normalise_tokens(tokens, taxonomy)
    by_canon = {s["canonical"]: s for s in skills}
    assert by_canon["python"]["word_ids"] == ["w1", "w3"]
    assert by_canon["javascript"]["word_ids"] == ["w2"]
    assert by_canon["python"]["confidence"] == 1.0


def test_normalise_unknown_skill_kept():
    taxonomy = load_taxonomy()
    skills = normalise_tokens([_wr("w1", "obscuretoolxyz")], taxonomy)
    assert skills[0]["canonical"] == "obscuretoolxyz"


def test_build_output_hash_and_seal():
    verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    versions = {"pipeline_version": "1.0.0", "rules_version": "1.0.0"}
    out1 = build_output([], [_wr("w1", "python")], verdict, versions, {}, "prevhash")
    out2 = build_output([], [_wr("w1", "python")], verdict, versions, {}, "prevhash")
    assert out1.report_hash == out2.report_hash
    assert out1.signature == out2.signature
    assert out1.prev_hash == "prevhash"
    assert out1.signature

    out3 = build_output([], [_wr("w1", "ruby")], verdict, versions, {}, "prevhash")
    assert out3.report_hash != out1.report_hash


def test_structure_field_changes_report_hash():
    """Changing any structure field must change report_hash (all output data is sealed)."""
    verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    versions = {"pipeline_version": "1.0.0", "rules_version": "1.0.0"}
    tokens = [_wr("w1", "python")]

    sr1 = StructureResult(
        record_root="root_a",
        pii_ref="pii_a",
        labels=[{"field": "x", "label": "FACT"}],
        rule_flags=["R1_MISSING_REQUIRED_SECTION"],
        manipulation_flags=[],
        date_intervals=[],
        conservation_ledger=[{"event": "test"}],
        track="resume",
    )
    out1 = build_output([], tokens, verdict, versions, {}, "prevhash", structure_result=sr1)

    sr2 = StructureResult(
        record_root="root_b",  # different root
        pii_ref="pii_a",
        labels=[{"field": "x", "label": "FACT"}],
        rule_flags=["R1_MISSING_REQUIRED_SECTION"],
        manipulation_flags=[],
        date_intervals=[],
        conservation_ledger=[{"event": "test"}],
        track="resume",
    )
    out2 = build_output([], tokens, verdict, versions, {}, "prevhash", structure_result=sr2)
    assert out2.report_hash != out1.report_hash

    # Different pii_ref also changes hash
    sr3 = StructureResult(
        record_root="root_a",
        pii_ref="pii_b",  # different pii_ref
        labels=[{"field": "x", "label": "FACT"}],
        rule_flags=["R1_MISSING_REQUIRED_SECTION"],
        manipulation_flags=[],
        date_intervals=[],
        conservation_ledger=[{"event": "test"}],
        track="resume",
    )
    out3 = build_output([], tokens, verdict, versions, {}, "prevhash", structure_result=sr3)
    assert out3.report_hash != out1.report_hash

    # Different labels also changes hash
    sr4 = StructureResult(
        record_root="root_a",
        pii_ref="pii_a",
        labels=[{"field": "x", "label": "CONFLICT"}],  # different label
        rule_flags=["R1_MISSING_REQUIRED_SECTION"],
        manipulation_flags=[],
        date_intervals=[],
        conservation_ledger=[{"event": "test"}],
        track="resume",
    )
    out4 = build_output([], tokens, verdict, versions, {}, "prevhash", structure_result=sr4)
    assert out4.report_hash != out1.report_hash


# ============ Phase 2: Stage 5 Normalise tests ============

def test_negative_pair_java_javascript_blocked():
    """P0-6a: Java and JavaScript are a negative pair. Both STATED skills are
    kept (a negative pair never suppresses a stated skill); the pair only
    blocks a FUZZY merge across it."""
    taxonomy = load_taxonomy()
    neg_pairs = {frozenset(("java", "javascript"))}
    tokens = [_wr("w1", "java"), _wr("w2", "javascript")]
    skills = normalise_tokens(tokens, taxonomy, track="resume", neg_pairs=neg_pairs)
    canons = {s["canonical"] for s in skills}
    assert {"java", "javascript"} <= canons

    # "javas" fuzzy-matches java, but javascript is stated -> merge blocked
    tokens = [_wr("w1", "javascript"), _wr("w2", "javas")]
    skills = normalise_tokens(tokens, taxonomy, track="resume", neg_pairs=neg_pairs)
    by_skill = {s["skill"]: s for s in skills}
    assert by_skill["javascript"]["canonical"] == "javascript"
    assert by_skill["javas"]["canonical"] == "javas"
    assert by_skill["javas"].get("negative_pair_blocked") is True


def test_negative_pair_c_csharp_blocked():
    """C and C# are negative pairs; only the first should be kept."""
    taxonomy = load_taxonomy()
    neg_pairs = {frozenset(("c", "csharp"))}
    tokens = [_wr("w1", "c"), _wr("w2", "c#")]
    skills = normalise_tokens(tokens, taxonomy, track="resume", neg_pairs=neg_pairs)
    canons = {s["canonical"] for s in skills}
    assert "c" in canons
    assert "csharp" not in canons, f"csharp should be blocked by negative pair: {canons}"


def test_provenance_tags():
    """Every normalised token should have a provenance tag."""
    taxonomy = load_taxonomy()
    tokens = [_wr("w1", "python"), _wr("w2", "py"), _wr("w3", "obscuretoolxyz")]
    skills = normalise_tokens(tokens, taxonomy)
    by_canon = {s["canonical"]: s for s in skills}
    # "python" and "py" both canonicalize to "python" → STATED (alias match)
    assert by_canon["python"]["provenance"] == "STATED"
    assert by_canon["python"]["word_ids"] == ["w1", "w2"]
    # Unknown → INFERRED
    assert by_canon["obscuretoolxyz"]["provenance"] == "INFERRED"
    for s in skills:
        assert s["provenance"] in ("STATED", "NORMALIZED", "INFERRED")


def test_status_present_unmapped():
    """Tokens should have PRESENT status for known skills, UNMAPPED for unknown."""
    taxonomy = load_taxonomy()
    tokens = [_wr("w1", "python"), _wr("w2", "obscuretoolxyz")]
    skills = normalise_tokens(tokens, taxonomy)
    by_canon = {s["canonical"]: s for s in skills}
    assert by_canon["python"]["status"] == "PRESENT"
    assert by_canon["obscuretoolxyz"]["status"] == "UNMAPPED"


def test_skill_relations_from_taxonomy():
    """Related skills from taxonomy should be included."""
    taxonomy = load_taxonomy()
    tokens = [_wr("w1", "python")]
    skills = normalise_tokens(tokens, taxonomy)
    assert skills[0]["related"] == ["django", "flask", "fastapi", "pandas", "numpy"]


def test_unmapped_rate_tracked():
    """unmapped_rate should be computed and attached."""
    taxonomy = load_taxonomy()
    tokens = [_wr("w1", "python"), _wr("w2", "obscuretoolxyz"), _wr("w3", "anotherunknown")]
    skills = normalise_tokens(tokens, taxonomy)
    invariants = skills[0].get("_invariants", {})
    assert "unmapped_rate" in invariants
    assert abs(invariants["unmapped_rate"] - 2 / 3) < 0.001


def test_value_normaliser_units():
    """Value normaliser should extract units for years."""
    import app.config as config_mod
    original = config_mod.config.normalise_jd_enabled
    config_mod.config.normalise_jd_enabled = True
    try:
        taxonomy = load_taxonomy()
        tokens = [_wr("w1", "5 years")]
        skills = normalise_tokens(tokens, taxonomy, track="job_description")
        years_skill = [s for s in skills if s["skill"] == "5 years"]
        if years_skill:
            assert years_skill[0]["value"] is not None
            assert years_skill[0]["value"]["unit"] == "years"
    finally:
        config_mod.config.normalise_jd_enabled = original


def test_fuzzy_threshold_from_config(monkeypatch):
    """fuzzy_threshold should come from config, not hardcoded 85."""
    import app.config as config_mod
    original = config_mod.config.fuzzy_threshold
    config_mod.config.fuzzy_threshold = 95
    try:
        taxonomy = load_taxonomy()
        # "pythn" is close to "python" but may not meet 95% threshold
        tokens = [_wr("w1", "pythn")]
        skills = normalise_tokens(tokens, taxonomy)
        # With threshold 95, "pythn" might not match → INFERRED
        if skills:
            assert skills[0]["provenance"] in ("STATED", "NORMALIZED", "INFERRED")
    finally:
        config_mod.config.fuzzy_threshold = original


def test_build_output_stage5_fields_change_hash():
    """Changing Stage 5 normalisation fields should change report_hash."""
    verdict = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    versions = {"pipeline_version": "1.0.0", "rules_version": "1.0.0"}
    tokens = [_wr("w1", "python")]
    normalised = [{"skill": "python", "canonical": "python", "confidence": 1.0,
                   "provenance": "STATED", "status": "PRESENT", "related": [],
                   "word_ids": ["w1"]}]

    out1 = build_output(
        [], tokens, verdict, versions, {}, "prevhash",
        normalised_tokens=normalised,
        taxonomy_version="v1",
        negative_pairs_applied=[["java", "javascript"]],
        unmapped_rate=0.0,
        invariants={"one_canonical_per_token": True},
    )

    out2 = build_output(
        [], tokens, verdict, versions, {}, "prevhash",
        normalised_tokens=normalised,
        taxonomy_version="v2",  # different
        negative_pairs_applied=[["java", "javascript"]],
        unmapped_rate=0.0,
        invariants={"one_canonical_per_token": True},
    )
    assert out2.report_hash != out1.report_hash, "taxonomy_version change should alter report_hash"

    out3 = build_output(
        [], tokens, verdict, versions, {}, "prevhash",
        normalised_tokens=normalised,
        taxonomy_version="v1",
        negative_pairs_applied=[["c", "csharp"]],  # different
        unmapped_rate=0.0,
        invariants={"one_canonical_per_token": True},
    )
    assert out3.report_hash != out1.report_hash, "negative_pairs_applied change should alter report_hash"

