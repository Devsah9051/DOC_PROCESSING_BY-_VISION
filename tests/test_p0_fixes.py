"""Regression tests for the P0 architecture-review fixes."""
from __future__ import annotations

from app.schemas import Verdict, Finding
from stages.s3_govern import govern_post


# ---------------------------------------------------------------------------
# P0-1: Stage 3 must not downgrade a Stage 2 QUARANTINE
# ---------------------------------------------------------------------------
def test_s3_keeps_s2_quarantine_even_when_findings_score_low():
    # Stage 2 quarantined on a weighted score of Medium findings; Stage 3's own
    # severity sum (2 x Medium = 4.0) is below its quarantine threshold.
    v = Verdict(
        status="QUARANTINE", score=7.0, rules=["MISMATCH", "GARBLED"],
        reasons=["weighted_score=7.00 >= quarantine_threshold=5.0"],
        findings=[
            Finding(rule_id="MISMATCH", evidence="page 0 text/OCR mismatch", severity="Medium", page=0),
            Finding(rule_id="GARBLED", evidence="garbled", severity="Medium", page=0),
        ],
    )
    result = govern_post("u-p01", "sha-p01", v)
    assert result["proceed"] is False
    assert result["file_state"].risk_tier == "QUARANTINE"
    assert "stage2_verdict=QUARANTINE" in result["reason"]


def test_s3_uses_real_finding_severities():
    v = Verdict(
        status="REVIEW", score=2.0, rules=["BIDI_CHAR", "LOW_CONTRAST"],
        reasons=["weighted_score=3.00 >= review_threshold=2.0"],
        findings=[
            Finding(rule_id="BIDI_CHAR", evidence="bidi", severity="Low"),
            Finding(rule_id="LOW_CONTRAST", evidence="contrast", severity="Low"),
        ],
    )
    result = govern_post("u-p01b", "sha-p01b", v)
    sevs = {f.rule_id: f.severity for f in result["file_state"].findings}
    # Previously every non-injection rule was forced to Medium.
    assert sevs == {"BIDI_CHAR": "Low", "LOW_CONTRAST": "Low"}
    assert result["file_state"].risk_tier == "REVIEW"
    assert result["proceed"] is True


def test_s3_fallback_rule_without_finding_only_injection_is_high():
    v = Verdict(status="REVIEW", score=4.0, rules=["MISMATCH"], reasons=["x", "MISMATCH: m"])
    result = govern_post("u-p01c", "sha-p01c", v)
    assert result["file_state"].findings[0].severity == "Medium"


# ---------------------------------------------------------------------------
# P0-2 / P0-3: downstream stages read clean words only; OCR-only docs work
# ---------------------------------------------------------------------------
from stages.s2_verify.verdict_engine import MatchedWord  # noqa: E402
from stages.s2_verify.ocr import OcrBox  # noqa: E402


def _mw(wid, text, cls, y=100.0, x=72.0, visible=True, flags=None):
    return MatchedWord(wid, 0, (x, y, x + 6 * len(text), y + 11), text, "text_layer",
                       visible, list(flags or []), cls, size=11.0, bold=False, color=0, font="Helv")


def _fake_verify(matched, ocr_only, status="CLEAN"):
    from app.schemas import Verdict
    from stages.s2_verify.verdict_engine import build_clean_text

    def fake(doc, sha256, cfg=None, **kw):
        clean_text = build_clean_text(matched, ocr_only)
        v = Verdict(status=status, score=0.0, rules=[], reasons=[])
        return [], [], matched, ocr_only, clean_text, v, [], "PARSED", "ca"
    return fake


def test_downstream_excludes_mismatch_and_text_source(clean_pdf, monkeypatch):
    import app.pipeline as pl
    matched = [
        _mw("w0", "Experience", "CORROBORATED", y=100),
        _mw("w1", "Python", "CORROBORATED", y=120),
        _mw("w2", "Kubernetes", "UNCORROBORATED_TEXT_MISMATCH", y=140, flags=["UNCORROBORATED_TEXT_MISMATCH"]),
        _mw("w3", "Rust", "TEXT_SOURCE", y=160, flags=["TEXT_SOURCE"]),
        _mw("w4", "Secret", "UNCORROBORATED_NOT_VISIBLE", y=180, visible=False, flags=["not_visible"]),
    ]
    monkeypatch.setattr(pl, "verify_pages", _fake_verify(matched, []))
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-p02")
    ids = {t.word_id for t in out.tokens}
    assert ids == {"w0", "w1"}
    texts = " ".join(s.text for s in out.sections)
    assert "Kubernetes" not in texts and "Rust" not in texts and "Secret" not in texts
    # Excluded words still feed manipulation evidence (M4 on the hidden word)
    assert any("w4" in mf.word_ids for mf in out.structure_manipulation_flags)


def test_ocr_only_document_reaches_s4_s5(clean_pdf, monkeypatch):
    import app.pipeline as pl
    ocr_only = [
        OcrBox(page=0, bbox=[72.0, 100.0, 160.0, 112.0], text="Experience", confidence=0.99),
        OcrBox(page=0, bbox=[72.0, 120.0, 260.0, 132.0], text="Python developer", confidence=0.98),
        OcrBox(page=0, bbox=[72.0, 120.0, 260.0, 132.0], text="dup position", confidence=0.98),
    ]
    monkeypatch.setattr(pl, "verify_pages", _fake_verify([], ocr_only, status="REVIEW"))
    out = pl.run_phase1(clean_pdf, "scan.pdf", "u-p03")
    assert out.verdict.status != "FAILED", out.verdict.reasons
    # ADR-047: one word record per OCR word (3 lines, 5 words)
    assert len(out.tokens) == 5
    assert all(t.source == "ocr" for t in out.tokens)
    assert len({t.word_id for t in out.tokens}) == 5  # ids unique
    assert out.structure_record_root
    assert any(s.name == "experience" for s in out.sections)


# ---------------------------------------------------------------------------
# P0-4 / P0-4b / P0-5: segmentation, content tree, DOCX/TXT structure
# ---------------------------------------------------------------------------
from app.schemas import WordRecord  # noqa: E402
from stages.s4_structure import extract_structure  # noqa: E402

RESUME_LINES = [
    # (text, size, bold)
    ("Jane Doe", 18.0, True),
    ("Senior Software Engineer", 12.0, False),
    ("jane@example.com | +1 555 123 4567", 10.0, False),
    ("Experience", 14.0, True),
    ("Acme Corp | Backend Engineer Jan 2020 - Present", 10.0, False),
    ("• Built payment APIs in Python", 10.0, False),
    ("Globex | Developer Jan 2018 - Dec 2019", 10.0, False),
    ("• Maintained Java services", 10.0, False),
    ("Projects", 14.0, True),
    ("Search Engine Jan 2021 - Mar 2021", 10.0, False),
    ("• Implemented ranking", 10.0, False),
    ("Chat App Apr 2021 - Jun 2021", 10.0, False),
    ("• Realtime messaging", 10.0, False),
    ("Skills", 14.0, True),
    ("Languages: Python, Java, Go", 10.0, False),
    ("Tools: Docker, Kubernetes", 10.0, False),
]


def _resume_records():
    recs = []
    wid = 0
    y = 72.0
    for text, size, bold in RESUME_LINES:
        x = 72.0
        for w in text.split():
            width = 6.0 * len(w)
            recs.append(WordRecord(word_id=f"w{wid}", page=1, bbox=[x, y, x + width, y + size],
                                   text=w, source="text_layer", visible=True, size=size, bold=bold))
            x += width + 5
            wid += 1
        y += 16.0
    return recs, "\n".join(t for t, _, _ in RESUME_LINES)


def test_header_block_kept_and_sections_newline_joined(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    recs, text = _resume_records()
    res = extract_structure(text, recs, track="resume")
    names = [s.name for s in res.sections]
    assert names[0] == "contact"
    assert "Jane Doe" in res.sections[0].text
    assert {"experience", "projects", "skills"} <= set(names)
    exp = next(s for s in res.sections if s.name == "experience")
    assert "\n" in exp.text  # not flattened onto one line
    assert "R1_MISSING_REQUIRED_SECTION" not in res.rule_flags


def test_content_tree_all_entries_and_name(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    monkeypatch.setattr(c.config, "structure_content_tree_enabled", True)
    recs, text = _resume_records()
    tree = extract_structure(text, recs, track="resume").content_tree
    assert tree is not None
    assert tree["personal"]["name"] == "Jane Doe"
    assert tree["personal"]["email"] == "jane@example.com"
    assert len(tree["experience"]) == 2
    assert tree["experience"][0]["org"] == "Acme Corp"
    assert tree["experience"][0]["is_present"] is True
    assert [p["name"] for p in tree["projects"]] == ["Search Engine", "Chat App"]
    cats = {c["category"]: c["items"] for c in tree["skills"]}
    assert cats["Languages"] == ["Python", "Java", "Go"]
    assert cats["Tools"] == ["Docker", "Kubernetes"]


def test_content_tree_changes_record_root(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    recs, text = _resume_records()
    monkeypatch.setattr(c.config, "structure_content_tree_enabled", False)
    a = extract_structure(text, recs).record_root
    monkeypatch.setattr(c.config, "structure_content_tree_enabled", True)
    b = extract_structure(text, recs).record_root
    assert a != b


def test_measured_line_pitch_used_for_gap_split(monkeypatch):
    """With a wide measured pitch (30pt), a 20pt gap must NOT split a section
    (the old hard-coded 12pt pitch split at 18pt)."""
    import app.config as c
    from stages.s4_structure import Line, _segment_sections
    lines = [
        Line(text="Experience", bbox=[72, 0, 160, 14], size_max=14, bold_ratio=1.0, line_class="HEADING", word_ids=["a"]),
        Line(text="Did things", bbox=[72, 30, 160, 40], size_max=10, gap_before=16, word_ids=["b"]),
        Line(text="AWARDS LIST", bbox=[72, 80, 160, 94], size_max=14, bold_ratio=1.0, gap_before=20,
             line_class="HEADING", word_ids=["c"]),
        Line(text="Prize", bbox=[72, 110, 160, 120], size_max=10, gap_before=16, word_ids=["d"]),
        # plain body line after a 40pt blank: must stay in the awards section
        Line(text="Another prize", bbox=[72, 160, 160, 170], size_max=10, gap_before=40, word_ids=["e"]),
    ]
    secs, _ = _segment_sections(lines, c.config, line_pitch=30.0, body_median_size=10.0)
    assert [s.name for s in secs] == ["experience", "awards"]
    assert secs[1].text.splitlines()[-1] == "Another prize"


def _make_text_bytes(text):
    return text.encode("utf-8")


def test_txt_upload_is_structured():
    import app.pipeline as pl
    body = "John Smith\nProduct Manager\njohn@example.com\n\nExperience\nInitech | PM Jan 2019 - Present\n- Led roadmap\n\nSkills\nSQL, Jira\n"
    out = pl.run_phase1(_make_text_bytes(body), "resume.txt", "u-p05")
    assert out.verdict.status == "REVIEW", out.verdict.reasons
    names = [s.name for s in out.sections]
    assert "contact" in names and "experience" in names and "skills" in names
    ys = {round(t.bbox[1]) for t in out.tokens}
    assert len(ys) > 1  # more than one line


# ---------------------------------------------------------------------------
# P0-6: Stage 5 keeps stated skills, uses the skills section, seals tokens
# ---------------------------------------------------------------------------
def test_s5_normalised_tokens_in_output_and_seal():
    import app.pipeline as pl
    from app.verifier import recompute_report_hash
    body = ("Jane Doe\nEngineer\n\nExperience\nAcme | Dev Jan 2020 - Present\n- Wrote things daily\n\n"
            "Skills\nLanguages: Java, JavaScript, Python\n")
    out = pl.run_phase1(body.encode(), "resume.txt", "u-p06")
    canons = {t["canonical"] for t in out.normalised_tokens}
    assert {"java", "javascript", "python"} <= canons  # stated skills not suppressed
    # prose words ("Wrote", "things") are not normalised as skills
    assert not ({"wrote", "things", "daily"} & {t["skill"].lower() for t in out.normalised_tokens})
    assert all(t["word_ids"] for t in out.normalised_tokens)
    assert out.invariants and out.unmapped_rate is not None
    assert "_invariants" not in out.normalised_tokens[0]
    assert recompute_report_hash(out) == out.report_hash
    tampered = out.model_copy(deep=True)
    tampered.normalised_tokens[0]["canonical"] = "cobol"
    assert recompute_report_hash(tampered) != out.report_hash


# ---------------------------------------------------------------------------
# P0-7: verifier L1-L3 pass on real output
# ---------------------------------------------------------------------------
def _capture_verifier(monkeypatch):
    import app.pipeline as pl
    seen = {}
    real = pl.append_log

    def cap(event, payload, *a, **k):
        if event == "VERIFIER_RESULT":
            seen.update(payload)
        return real(event, payload, *a, **k)
    monkeypatch.setattr(pl, "append_log", cap)
    monkeypatch.setattr(pl.config, "verifier_enabled", True)
    return seen


def test_verifier_l1_l2_l3_pass_on_real_pdf(clean_pdf, monkeypatch):
    import app.pipeline as pl
    seen = _capture_verifier(monkeypatch)
    out = pl.run_phase1(clean_pdf, "resume.pdf", "u-p07")
    assert out.verdict.status == "CLEAN", out.verdict.reasons
    assert set(seen["levels"]) == {"L1", "L2", "L3"}, seen
    assert seen["all_passed"], seen["levels"]


def test_verifier_l1_l2_pass_on_txt(monkeypatch):
    import app.pipeline as pl
    seen = _capture_verifier(monkeypatch)
    pl.run_phase1(b"Jane Doe\n\nSkills\nPython, SQL, Docker, Linux\n", "r.txt", "u-p07b")
    assert set(seen["levels"]) == {"L1", "L2"}
    assert seen["all_passed"], seen["levels"]


def test_verifier_l1_detects_tampering_and_bad_seal(clean_pdf):
    import app.pipeline as pl
    from app.verifier import verify_l1_integrity
    out = pl.run_phase1(clean_pdf, "resume.pdf", "u-p07c")
    assert verify_l1_integrity(out).passed
    t = out.model_copy(deep=True)
    t.sections[0].text += " injected"
    assert not verify_l1_integrity(t).passed
    t2 = out.model_copy(deep=True)
    t2.signature = out.signature[:-4] + "AAA="
    assert not verify_l1_integrity(t2).passed


def test_verifier_flag_defaults_consistent():
    from app.config import Config
    assert Config().verifier_enabled is False
    assert Config.load().verifier_enabled is False


# ---------------------------------------------------------------------------
# P0-8: async path audits terminal outcomes exactly like the sync path
# ---------------------------------------------------------------------------
import asyncio  # noqa: E402
import pytest  # noqa: E402


def _record_audits(monkeypatch):
    import app.pipeline as pl
    calls = {"audit": [], "scan": []}
    monkeypatch.setattr(pl, "audit_insert",
                        lambda uid, sha, tier, rules, payload=None: calls["audit"].append((tier, list(rules))))
    monkeypatch.setattr(pl, "scan_result_insert_full",
                        lambda **kw: calls["scan"].append(kw["threat_name"]))
    return calls


@pytest.mark.parametrize("fixture_name", ["corrupt_pdf", "oversized_pdf", "javascript_pdf"])
def test_async_terminal_outcomes_audited_like_sync(fixture_name, request, monkeypatch):
    import app.pipeline as pl
    data = request.getfixturevalue(fixture_name)
    calls = _record_audits(monkeypatch)
    sync_out = pl.run_phase1(data, "x.pdf", "u-sync")
    sync_calls = {k: list(v) for k, v in calls.items()}
    calls["audit"].clear()
    calls["scan"].clear()
    async_out = asyncio.run(pl.run_phase1_async(data, "x.pdf", "u-async"))
    assert async_out.verdict.status == sync_out.verdict.status
    assert sync_calls["audit"], "sync path should audit terminal outcome"
    assert calls["audit"] == sync_calls["audit"]
    assert calls["scan"] == sync_calls["scan"]
