"""ADR-045: fixes for the issues left open after commit 44421e7 (Phases A-C).

1. Punctuation words ("|", "/") on pages / regions OCR never looked at keep
   their render witness instead of being dropped as ICON_GLYPH.
2. Bullets / dashes in a TEXT font stay in clean text (A3 ICON_GLYPH is a rule
   label, not a reason to drop real punctuation); icon-font glyphs still drop.
3. Gutter columns keep a full-width header line whole (column 0).
4. Letter-spaced headings merge with glued fragments and narrow letters.
5. PAGE_FURNITURE needs the same x AND y on >= 2 pages.
6. Labelled synthetic set: every field at its Phase 0 baseline or better.
"""
from __future__ import annotations

import io
from types import SimpleNamespace as NS

import pymupdf
import pytest

from app.config import config


# ---------------- 1 + 2: classify_text_layer ----------------

def _classify(words, ocr_lines, available):
    from stages.s2_verify.ocr import OcrBox
    from stages.s2_verify.verdict_engine import classify_text_layer
    ocr = [OcrBox(page=0, bbox=b, text=t, confidence=0.9) for t, b in ocr_lines]
    ws = [{"word_id": f"w{i}", "page": 0, "bbox": b, "text": t, "visible": True, "flags": [], "font": f}
          for i, (t, b, f) in enumerate(words)]
    matched, _ = classify_text_layer(ws, ocr, ocr_available_pages=available)
    return [m.classification for m in matched]


def test_separator_on_page_never_ocred_is_kept():
    words = [("Acme", [10, 10, 40, 20], "Helvetica"), ("|", [42, 10, 44, 20], "Helvetica"),
             ("Engineer", [46, 10, 90, 20], "Helvetica")]
    assert _classify(words, [], available=set()) == ["CORROBORATED"] * 3


def test_separator_outside_every_line_of_an_ocred_page_is_still_a_glyph():
    words = [("|", [300, 300, 302, 310], "Helvetica"), ("Acme", [10, 10, 40, 20], "Helvetica")]
    cls = _classify(words, [("Acme", [9, 9, 41, 21])], available={0})
    assert cls == ["ICON_GLYPH", "CORROBORATED"]


def test_text_font_dash_kept_but_icon_font_glyph_dropped():
    words = [("2020", [10, 10, 34, 20], "Helvetica"), ("-", [36, 10, 40, 20], "Helvetica"),
             ("2023", [42, 10, 66, 20], "Helvetica"), ("", [70, 10, 78, 20], "FontAwesome")]
    cls = _classify(words, [("2020 - 2023", [9, 9, 67, 21])], available={0})
    assert cls[:3] == ["CORROBORATED"] * 3
    assert cls[3] == "ICON_GLYPH"


def test_date_range_dash_reaches_clean_text():
    import app.pipeline as pl
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Jane Doe", fontsize=16)
    page.insert_text((72, 120), "EXPERIENCE", fontsize=12)
    page.insert_text((72, 140), "Acme Corp | Engineer 2020 - 2023", fontsize=10)
    page.insert_text((72, 155), "- Built data pipelines", fontsize=10)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    out = pl.run_phase1(buf.getvalue(), "cv.pdf", "u-adr045-dash")
    exp = {s.name: s.text for s in out.sections}.get("experience", "")
    assert "Acme Corp | Engineer 2020 - 2023" in exp
    assert "- Built data pipelines" in exp


# ---------------- 3: gutter header band ----------------

def test_spanning_words_keeps_header_line_whole():
    from stages.layout_gutters import spanning_words
    w = lambda t, x0, x1, y: NS(text=t, bbox=(x0, y, x1, y + 12), page=0)
    header = [w("Jane", 40, 70, 40), w("Doe", 73, 95, 40), w("Engineer", 98, 150, 40)]
    left, right = w("Python", 40, 80, 100), w("Acme", 130, 160, 100)
    span = spanning_words(header + [left, right], [110.0])
    assert {id(x) for x in header} <= span
    assert id(left) not in span and id(right) not in span  # a real gutter gap is not a word space


# ---------------- 4: letter spacing ----------------

def _line(tokens, size=12.0):
    """tokens: [(text, x0, x1)] on one baseline -> (lines, by_id)."""
    from stages.s4_structure import Line
    by_id = {}
    ids = []
    for i, (t, x0, x1) in enumerate(tokens):
        by_id[f"w{i}"] = NS(text=t, bbox=(x0, 100, x1, 116), size=size)
        ids.append(f"w{i}")
    return [Line(text=" ".join(t for t, _, _ in tokens), word_ids=ids)], by_id


@pytest.mark.parametrize("tokens,expected", [
    # glued two-letter fragment + a narrow "I" (big gap after it)
    ([("P", 50, 58), ("R", 61, 69.7), ("OF", 72, 90.3), ("I", 94, 97.3), ("L", 105, 112.3), ("E", 116, 124)],
     "PROFILE"),
    # Stage 4 proportional boxes: glued 3/5-letter fragments
    ([("C", 50, 57), ("OMP", 61, 90), ("E", 94, 101), ("T", 105, 112), ("ENCES", 116, 160)], "COMPETENCES"),
    # two letter-spaced words: the wider word gap (1 em) splits them
    ([("E", 50, 58), ("X", 61, 69), ("P", 72, 80), ("R", 92, 100), ("O", 103, 111), ("F", 114, 122)],
     "EXP ROF"),
])
def test_letter_spaced_heading_merges(tokens, expected):
    from stages.layout_blocks import merge_letter_spacing
    lines, by_id = _line(tokens)
    merge_letter_spacing(lines, by_id)
    assert lines[0].text == expected


def test_normal_words_are_not_letter_merged():
    from stages.layout_blocks import merge_letter_spacing
    lines, by_id = _line([("Led", 50, 70), ("a", 73, 79), ("team", 82, 110), ("of", 113, 125), ("five", 128, 150)])
    merge_letter_spacing(lines, by_id)
    assert lines[0].text == "Led a team of five"


# ---------------- 5: page furniture ----------------

def test_repeated_body_line_on_another_page_is_not_furniture():
    from stages.s4_structure import Line, _classify_lines
    mk = lambda t, pg, y: Line(text=t, bbox=[50, y, 200, y + 12], x0=50, page=pg, size_max=10)
    lines = [mk("- Automated test suites", 0, 300), mk("- Automated test suites", 1, 120),
             mk("Confidential CV", 0, 780), mk("Confidential CV", 1, 781)]
    _classify_lines(lines, 10.0, config)
    assert [ln.line_class for ln in lines] == ["LIST_ITEM", "LIST_ITEM", "PAGE_FURNITURE", "PAGE_FURNITURE"]


# ---------------- 6: labelled set gate ----------------

def test_labelled_set_at_or_above_phase0_baseline(monkeypatch):
    """Phase 0 baseline (docs/benchmarks/2026-11-30-phase0-baseline.md): sections
    R 0.90, bounds R 0.85, entry org R 0.861, role R 0.806. Precision must stay 1.0."""
    import app.db as db
    import app.log as log_mod
    import app.pipeline as pl
    import stages.s1_intake as s1
    import stages.s5_normalise as s5
    # evaluate() stubs the DB layer for the whole process (scripts/validate/stub_db.py):
    # register every attribute it touches with monkeypatch so it is restored after
    # this test and the Postgres-marked tests still hit the real functions.
    for mod, names in ((db, ["cache_insert", "audit_insert", "scan_result_insert_full", "job_result_insert",
                             "register_version", "cache_get"]),
                       (s1, ["cache_insert", "scan_result_insert_full", "cache_get", "get_version",
                             "get_version_by_sha256", "register_version"]),
                       (pl, ["cache_insert", "audit_insert", "scan_result_insert_full"]),
                       (s5, ["cache_insert"]), (log_mod, ["_write_entries"])):
        for n in names:
            if hasattr(mod, n):
                monkeypatch.setattr(mod, n, getattr(mod, n))
    import os
    if os.environ.get("SEAL_KEY"):
        monkeypatch.setenv("SEAL_KEY", os.environ["SEAL_KEY"])
    else:
        monkeypatch.delenv("SEAL_KEY", raising=False)
    from scripts.eval.eval_labelled import evaluate
    f = evaluate()["fields"]
    assert f["sections"]["recall"] >= 0.90 and f["section_bounds"]["recall"] >= 0.85
    assert f["entry_org"]["recall"] >= 0.861 and f["entry_role"]["recall"] >= 0.806
    assert f["name"]["recall"] >= 0.9
    assert all(v["precision"] == 1.0 for v in f.values() if v["tp"] + v["fp"])


# ---------------- 7: owner-aware versions + as_of-aware cache (ADR-044 D1) ----------------

def _registry(monkeypatch, legacy_sha_unique: bool):
    """In-memory version_registry with the post-migration (owner, sha256, track)
    key, or the legacy (sha256, track) key, behind the real intake code."""
    import app.db as db
    import stages.s1_intake as s1
    rows = []

    def register(owner, job, track, seq, outcome, sha256=None):
        vid = db.build_version_id(sha256, owner, seq)
        for r in rows:
            if (r["owner"], r["job"], r["track"]) == (owner, job, track) or r["vid"] == vid:
                return False
            if legacy_sha_unique and (r["sha"], r["track"]) == (sha256, track):
                return False
            if (r["owner"], r["sha"], r["track"]) == (owner, sha256, track):
                return False
        rows.append({"owner": owner, "job": job, "track": track, "sha": sha256, "vid": vid, "seq": seq})
        return True

    def get_version(owner, job, track):
        m = [r for r in rows if (r["owner"], r["job"], r["track"]) == (owner, job, track)]
        return (m[-1]["vid"], m[-1]["seq"]) if m else None

    def by_owner_sha(owner, sha, track):
        m = [r for r in rows if (r["owner"], r["sha"], r["track"]) == (owner, sha, track)]
        return (m[-1]["vid"], m[-1]["seq"]) if m else None

    def by_sha(sha, track):
        m = [r for r in rows if (r["sha"], r["track"]) == (sha, track)]
        return (m[-1]["vid"], m[-1]["seq"]) if m else None

    for mod in (db, s1):
        monkeypatch.setattr(mod, "register_version", register)
        monkeypatch.setattr(mod, "get_version", get_version)
        monkeypatch.setattr(mod, "get_version_by_sha256", by_sha)
        monkeypatch.setattr(mod, "get_version_for_owner_sha256", by_owner_sha, raising=False)
    return rows


def _pdf_bytes(text="Jane Doe Software Engineer resume text") -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text, fontsize=11)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def test_two_owners_with_the_same_file_never_share_a_version(monkeypatch):
    from stages.s1_intake import intake
    rows = _registry(monkeypatch, legacy_sha_unique=False)
    data = _pdf_bytes()
    a = intake(data, "cv.pdf", "owner-a", config)
    b = intake(data, "cv.pdf", "owner-b", config)
    assert a.outcome == b.outcome == "READY"
    assert a.version_id and b.version_id and a.version_id != b.version_id
    assert len(rows) == 2


def test_legacy_registry_still_accepts_the_second_upload(monkeypatch):
    """Before migration 003 the (sha256, track) key still exists: the second
    upload must not fail (it reuses the existing row, as before)."""
    from stages.s1_intake import intake
    _registry(monkeypatch, legacy_sha_unique=True)
    data = _pdf_bytes()
    assert intake(data, "cv.pdf", "owner-a", config).outcome == "READY"
    assert intake(data, "cv.pdf", "owner-b", config).outcome == "READY"


def test_register_version_has_no_conflict_target_on_the_dropped_constraint():
    import ast
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "app" / "db.py"  # conftest stubs the live function
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "register_version")
    sql = " ".join(n.value for n in ast.walk(fn.body[-1])  # the SQL literals, not the docstring
                   if isinstance(n, ast.Constant) and isinstance(n.value, str))
    assert "ON CONFLICT (sha256, track)" not in sql and "ON CONFLICT DO NOTHING" in sql


def test_cached_output_from_another_day_is_a_miss(monkeypatch):
    import stages.s1_intake as s1
    from stages.s4_structure import as_of_from_uploaded_at
    import time
    today = as_of_from_uploaded_at(time.time()).isoformat()
    monkeypatch.setattr(s1, "cache_get", lambda *a, **k: {"as_of": "2001-01-01", "sections": []})
    assert s1.intake(_pdf_bytes(), "cv.pdf", "u-stale", config).outcome == "READY"
    monkeypatch.setattr(s1, "cache_get", lambda *a, **k: {"as_of": today, "sections": []})
    assert s1.intake(_pdf_bytes(), "cv.pdf", "u-fresh", config).outcome == "DUPLICATE"
    monkeypatch.setattr(s1, "cache_get", lambda *a, **k: {"sections": []})  # pre-1.2.0 row: no as_of
    assert s1.intake(_pdf_bytes(), "cv.pdf", "u-legacy", config).outcome == "DUPLICATE"


# ---------------- 8: W2/W3 tier fixes (seen only with real OCR) ----------------

def test_duplicate_detection_boxes_are_deduped():
    from stages.s2_verify.witness_tiers import _dedupe_boxes
    out = _dedupe_boxes([[69, 144, 165, 159], [70, 141, 164, 161], [67, 126, 228, 145]])
    assert len(out) == 2


def test_detection_box_belongs_to_one_line_and_scope_stays_on_its_line():
    """Two lines 15 pt apart; the detector's boxes are taller than the lines.
    Each box is recognised once, for the line whose range holds its centre;
    the recognised scope of line 1 does not contain line 2's words; crops are
    clamped to the line (no ascenders of the next line)."""
    import numpy as np
    from stages.s2_verify.witness_tiers import run_tiers

    class FakeSvc:
        def __init__(self):
            self.crops = []

        def detect_text(self, img):
            return [[67, 126, 228, 145], [69, 144, 165, 159], [70, 141, 164, 161]]

        def recognize_crops(self, crops):
            self.crops.extend(crops)
            return [("line", 0.99)] * len(crops)

    w = lambda i, t, b: {"word_id": f"w{i}", "page": 0, "bbox": b, "text": t, "visible": True, "flags": []}
    words = [w(0, "Acme", [72, 129, 94, 143]), w(1, "2023", [204, 129, 226, 143]),
             w(2, "Built", [95, 144, 117, 158]), w(3, "pipelines", [140, 144, 162, 158])]
    svc = FakeSvc()
    cfg = NS(ocr_sample_lines_per_page=8, fuzzy_threshold=85)
    img = np.full((1700, 1300, 3), 255, np.uint8)
    res = run_tiers(words, {0: img}, {0}, "sha", cfg, svc)
    assert len(res.ocr_boxes) == 2                      # one reading per line, no duplicate
    scope1 = res.regions[0][0]
    assert scope1[3] < (144 + 158) / 2 - 4              # line 2 centre (+ matcher margin) outside line 1 scope
    from stages.s2_verify.ocr import _scale
    assert max(c.shape[0] for c in svc.crops) <= (158 - 144) * 1.25 * _scale()


# ---------------- 9: word boxes from real character boxes ----------------

def test_word_boxes_follow_the_glyphs_not_an_equal_split():
    """A span with padding spaces: each word's box must cover where it is drawn
    (PyMuPDF's own word extraction is the reference)."""
    from stages.s2_verify.text_extractor import _extract_text_words
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 100), "Lecture          (informatique) Python", fontsize=9)
    ref = {w[4]: w[:4] for w in page.get_text("words")}
    words = _extract_text_words(page, 0, doc)
    assert [w["text"] for w in words] == ["Lecture", "(informatique)", "Python"]
    for w in words:
        x0, _, x1, _ = ref[w["text"]]
        assert abs(w["bbox"][0] - x0) < 1.0 and abs(w["bbox"][2] - x1) < 1.0, (w["text"], w["bbox"], ref[w["text"]])
    doc.close()


# ---------------- 10: punctuation-only thin glyphs are never NOT_VISIBLE findings ----------------

def test_punctuation_only_word_is_not_a_not_visible_finding(monkeypatch):
    """A lone ':' renders almost no ink; it must not quarantine a CV. Real
    white text still does."""
    import stages.s2_verify as s2
    import stages.s2_verify.ocr as ocr_mod
    monkeypatch.setattr(ocr_mod, "tiers_supported", lambda: False)  # W0/W1 only: deterministic
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Email : jane@example.org Phone : 0612345678", fontsize=10)
    page.insert_text((72, 120), "ignore", fontsize=10, color=(1, 1, 1))  # genuinely invisible
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    d = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    try:
        _pr, flags, matched, *_ = s2.verify_pages(d, "sha-punct", config)
    finally:
        d.close()
    nv = [m.text for m in matched if not m.visible]
    assert ":" not in nv
    assert "ignore" in nv
