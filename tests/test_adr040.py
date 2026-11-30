"""ADR-040: Phase 2.1 - sealed as_of / key id, typed-entry attestation,
offline L2 with provenance check, taxonomy version, raw roles, versioning."""
from __future__ import annotations

import base64
import io
import json

import pymupdf
import pytest

import app.pipeline as pl
from app.config import config
from app.schemas import Phase1Output
from app.verifier import (
    verify_l1_integrity, verify_l2_reproduce, recompute_report_hash, provenance_check,
)

RESUME_TXT = (
    "Jane Doe\nSoftware Engineer\njane@example.com\n\n"
    "Experience\n"
    "Acme Corp | Backend Engineer Jan 2020 - Present\n"
    "- Built Python services\n"
    "Beta Inc | Developer Jan 2017 - Dec 2019\n"
    "- Led Java migration\n\n"
    "Education\n"
    "MIT | BSc Computer Science 2013 - 2017\n\n"
    "Skills\nLanguages: Python, Java, JavaScript\n"
)


def _resume_pdf(two_pages: bool = False) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    y = 60

    def line(p, text, size=11, bold=False):
        nonlocal y
        p.insert_text((60, y), text, fontsize=size, fontname="hebo" if bold else "helv")
        y += size + 7

    line(page, "Jane Doe", 16, True)
    line(page, "Software Engineer")
    line(page, "jane@example.com")
    y += 10
    line(page, "EXPERIENCE", 13, True)
    line(page, "Acme Corp | Backend Engineer Jan 2020 - Present")
    line(page, "- Built Python services")
    if two_pages:
        y = 720
        line(page, "Beta Inc | Developer Jan 2017 - Dec 2019")
        page = doc.new_page(width=612, height=792)
        y = 60
        line(page, "- Led Java migration")
        line(page, "- Shipped Kafka pipelines")
    else:
        line(page, "Beta Inc | Developer Jan 2017 - Dec 2019")
        line(page, "- Led Java migration")
    y += 10
    line(page, "EDUCATION", 13, True)
    line(page, "MIT | BSc Computer Science 2013 - 2017")
    y += 10
    line(page, "SKILLS", 13, True)
    line(page, "Languages: Python, Java, JavaScript")
    buf = io.BytesIO()
    doc.save(buf, deflate=True)
    doc.close()
    return buf.getvalue()


@pytest.fixture
def txt_out():
    return pl.run_phase1(RESUME_TXT.encode(), "resume.txt", "u-adr040-txt")


def _stored(out: Phase1Output) -> Phase1Output:
    return Phase1Output.model_validate(json.loads(out.model_dump_json()))


# ---------------- Step 1: as_of + key id ----------------

def test_as_of_sealed_and_l2_offline_from_stored_json(txt_out):
    assert txt_out.as_of and len(txt_out.as_of) == 10
    assert txt_out.versions["pipeline_version"] == "1.4.1"
    stored = _stored(txt_out)
    r = verify_l2_reproduce(stored)  # no in-memory context at all
    assert r.passed, r.detail
    assert verify_l1_integrity(stored).passed


def test_changing_as_of_changes_hash_and_durations(txt_out):
    t = txt_out.model_copy(deep=True)
    t.as_of = "2030-06-01"
    assert recompute_report_hash(t) != txt_out.report_hash
    from stages.s4_structure import extract_structure
    from app.verifier import clean_inputs_from_output
    text, words = clean_inputs_from_output(txt_out)
    a = extract_structure(text, words, as_of=txt_out.as_of).content_tree
    b = extract_structure(text, words, as_of="2030-06-01").content_tree
    cur_a = [e for e in a["experience"] if e.get("is_present")][0]
    cur_b = [e for e in b["experience"] if e.get("is_present")][0]
    assert cur_b["duration_months"] > cur_a["duration_months"]


def test_seal_key_id_sealed_and_public_key(txt_out, monkeypatch):
    from app.seal import signer_public_key_b64, key_id_for
    from app import seal as seal_mod
    pk = signer_public_key_b64()
    assert txt_out.seal_key_id == key_id_for(pk) and len(txt_out.seal_key_id) == 16
    # independent verification key via SEAL_PUBLIC_KEY
    monkeypatch.setenv("SEAL_PUBLIC_KEY", pk)
    assert verify_l1_integrity(txt_out).passed
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    other = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setenv("SEAL_PUBLIC_KEY", base64.b64encode(other).decode())
    assert not verify_l1_integrity(txt_out).passed  # wrong public key -> L1 fails
    # tampering the key id fails too
    monkeypatch.delenv("SEAL_PUBLIC_KEY")
    t = txt_out.model_copy(deep=True)
    t.seal_key_id = "0" * 16
    assert not verify_l1_integrity(t).passed


def test_stored_1_1_0_output_still_passes_l1():
    from app.seal import seal_fields
    from app.hash import norm_hash, state_hash
    from app.verifier import V12_FIELDS, V13_FIELDS, V14_FIELDS
    out = pl._failed_output("sha-old", "old failure", {})
    out.versions = {"pipeline_version": "1.1.0", "rules_version": "1.0.0"}
    newer = V12_FIELDS | V13_FIELDS | V14_FIELDS  # a genuine 1.1.0 row has none of these
    out.report_hash = norm_hash(out.model_dump(exclude={"signature", "report_hash", "timings_ms"} | newer))
    out.signature = seal_fields(out.report_hash, state_hash({}), out.versions)
    stored = Phase1Output.model_validate(json.loads(out.model_dump_json(exclude=newer)))
    assert stored.seal_key_id is None
    assert verify_l1_integrity(stored).passed


# ---------------- Step 2: layering + verifier levels ----------------

def test_stage5_data_not_in_record_root(txt_out):
    """record_root is sealed in Stage 4; changing Stage 5 output must not
    change it (only report_hash)."""
    from stages.s4_structure import extract_structure
    from app.verifier import clean_inputs_from_output
    text, words = clean_inputs_from_output(txt_out)
    sr = extract_structure(text, words, as_of=txt_out.as_of)
    assert sr.record_root == txt_out.structure_record_root
    t = txt_out.model_copy(deep=True)
    t.normalised_tokens[0]["canonical"] = "cobol"
    t.taxonomy_version = "tampered"
    assert t.structure_record_root == txt_out.structure_record_root
    assert recompute_report_hash(t) != txt_out.report_hash


def test_l2_detects_tampered_entry_word_id_and_bbox(txt_out):
    assert provenance_check(txt_out) == []
    t = _stored(txt_out)
    t.structure_content_tree["experience"][0]["word_ids"][0] = "nope"
    assert not verify_l2_reproduce(t).passed
    t = _stored(txt_out)
    t.structure_content_tree["experience"][0]["spans"][0]["bbox"][0] += 5
    assert provenance_check(t)
    assert not verify_l2_reproduce(t).passed


def test_l3_still_stage2_reread():
    from app.verifier import verify_l3_reread
    data = _resume_pdf()
    out = pl.run_phase1(data, "resume.pdf", "u-adr040-l3")
    r = verify_l3_reread(out, data)
    assert r.passed, r.detail
    assert "recomputed_ca" in r.detail


def test_taxonomy_version_independent(tmp_path, txt_out):
    from stages.s5_normalise import taxonomy_version, TAXONOMY_PATH
    import hashlib
    v = taxonomy_version()
    assert v != config.rules_version
    assert txt_out.taxonomy_version == v
    raw = TAXONOMY_PATH.read_bytes()
    assert v == hashlib.sha256(raw).hexdigest()[:12] or "version:" in raw.decode()
    p = tmp_path / "t.yaml"
    p.write_text("version: tax-7\nskills: {}\n", encoding="utf-8")
    assert taxonomy_version(p) == "tax-7"
    from app.hash import parser_build_id
    import stages.s5_normalise as s5
    a = parser_build_id(config)
    orig = s5.taxonomy_version
    s5.taxonomy_version = lambda path=None: "other"
    try:
        assert parser_build_id(config) != a  # part of the cache key
    finally:
        s5.taxonomy_version = orig


def test_roles_kept_raw_unmapped(txt_out):
    roles = txt_out.normalised_roles
    assert roles and all(r["status"] == "UNMAPPED" for r in roles)
    tree_roles = {e["role"] for e in txt_out.structure_content_tree["experience"] if e.get("role")}
    assert {r["raw"] for r in roles if r["entry_type"] == "experience"} == tree_roles


def test_field_provenance_completeness_confidence(txt_out):
    exp = txt_out.structure_content_tree["experience"]
    assert len(exp) == 2
    for e in exp:
        fp = e["field_provenance"]
        assert set(fp.values()) <= {"STATED", "DERIVED"}
        assert fp.get("duration") == "DERIVED"
        assert e["completeness"] in ("COMPLETE", "PARTIAL")
        assert e["provenance"] == ("DERIVED" if any(v == "DERIVED" for k, v in fp.items() if k != "duration") else "STATED")
        assert 0.0 <= e["confidence"] <= 1.0 and round(e["confidence"], 2) == e["confidence"]
    acme = exp[0]
    assert acme["org"] == "Acme Corp" and acme["field_provenance"]["org"] == "STATED"
    assert acme["completeness"] == "COMPLETE"
    assert txt_out.confidence_model == "v1"
    assert txt_out.structure_content_tree["confidence_model"] == "v1"
    # PRESENT/UNMAPPED stay reserved for Stage 5 taxonomy mapping
    assert "PRESENT" not in json.dumps(txt_out.structure_content_tree)


def test_confidence_deterministic_and_model_sealed(txt_out):
    again = pl.run_phase1(RESUME_TXT.encode(), "resume.txt", "u-adr040-txt")
    assert [e["confidence"] for e in again.structure_content_tree["experience"]] == \
           [e["confidence"] for e in txt_out.structure_content_tree["experience"]]
    t = txt_out.model_copy(deep=True)
    t.confidence_model = "v2"
    assert recompute_report_hash(t) != txt_out.report_hash


def test_multi_page_entry_has_two_spans():
    out = pl.run_phase1(_resume_pdf(two_pages=True), "resume.pdf", "u-adr040-2p")
    beta = [e for e in out.structure_content_tree["experience"] if (e.get("org") or "").startswith("Beta")]
    assert beta, out.structure_content_tree["experience"]
    spans = beta[0]["spans"]
    assert [s["page"] for s in spans] == [0, 1], spans
    assert beta[0]["page"] == 0
    assert provenance_check(out) == []


def test_every_tree_item_traceable_inside_its_section():
    out = pl.run_phase1(_resume_pdf(), "resume.pdf", "u-adr040-trace")
    tree = out.structure_content_tree
    sec_ids = {s.name: set(s.word_ids) for s in out.sections}
    for et in ("experience", "education"):
        for e in tree[et]:
            assert e["word_ids"], (et, e)
            assert set(e["word_ids"]) <= sec_ids[et]
    for cat in tree["skills"]:
        for ref in cat["item_refs"]:
            assert ref["word_ids"] and set(ref["word_ids"]) <= sec_ids["skills"], ref
    personal = tree["personal"]
    for f, ref in personal["field_refs"].items():
        assert ref["word_ids"] and set(ref["word_ids"]) <= sec_ids["contact"], (f, ref)


def test_jd_content_tree_unchanged():
    from stages.s4_structure import extract_structure, _attest_content_tree
    tree = {"experience": [{"org": "X"}], "skills": []}
    assert _attest_content_tree(dict(tree), [], [], [], [], None, "job_description") == tree


def test_stored_rows_with_date_intervals_verify_after_json_roundtrip(monkeypatch):
    """Stage 4 dataclasses used to be hashed by repr: a stored row (dicts) could
    never re-verify. 1.2.0 hashes canonical dicts; 1.1.0 rows are recomputed
    through the dataclass repr, so both verify from storage."""
    for version in ("1.2.0", "1.1.0"):
        monkeypatch.setattr(config, "pipeline_version", version)
        out = pl.run_phase1(RESUME_TXT.encode(), "resume.txt", f"u-rt-{version}")
        assert out.structure_date_intervals
        assert out.versions["pipeline_version"] == version
        assert verify_l1_integrity(_stored(out)).passed, version
