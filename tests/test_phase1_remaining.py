"""Regression tests for the remaining Phase 1 gaps (ADR-038)."""
from __future__ import annotations

import asyncio

import numpy as np
import pytest

from app.schemas import WordRecord


# ---------------------------------------------------------------------------
# P0-1: PaddleOCR 2.x / 3.x compatibility
# ---------------------------------------------------------------------------
BOX = [[10, 20], [110, 20], [110, 40], [10, 40]]
BOX2 = [[10, 60], [90, 60], [90, 80], [10, 80]]


class _Res3x:
    def __init__(self):
        self.boxes = np.array([BOX, BOX2], dtype=float)
        self.texts = ["Jane Doe", "Engineer"]
        self.scores = [0.98, 0.91]


class _Res3xDict(dict):
    pass


def _expected():
    return [([10.0, 20.0, 110.0, 40.0], "Jane Doe", 0.98), ([10.0, 60.0, 90.0, 80.0], "Engineer", 0.91)]


def test_parse_2x_and_3x_shapes_identical():
    from stages.s2_verify.ocr import parse_ocr_output
    res_2x = [[[BOX, ("Jane Doe", 0.98)], [BOX2, ("Engineer", 0.91)]]]
    res_3x_attr = [_Res3x()]
    res_3x_dict = [_Res3xDict(rec_texts=["Jane Doe", "Engineer"], rec_scores=[0.98, 0.91],
                              rec_polys=[np.array(BOX), np.array(BOX2)])]
    assert parse_ocr_output(res_2x) == _expected()
    assert parse_ocr_output(res_3x_attr) == _expected()
    assert parse_ocr_output(res_3x_dict) == _expected()
    assert parse_ocr_output([None]) == []  # 2.x: image with no text
    assert parse_ocr_output(None) == []


def test_invoke_prefers_ocr_then_predict():
    from stages.s2_verify.ocr import invoke_ocr

    class V2:
        def ocr(self, img):
            return "ocr"

    class V3:
        def predict(self, img):
            return "predict"
    assert invoke_ocr(V2(), None) == "ocr"
    assert invoke_ocr(V3(), None) == "predict"


def test_constructor_falls_back_without_show_log(monkeypatch):
    import sys
    import types
    import stages.s2_verify.ocr as ocr_mod
    calls = []

    class FakePaddleOCR:
        def __init__(self, **kw):
            calls.append(kw)
            if "show_log" in kw:
                raise TypeError("unexpected keyword show_log")

    monkeypatch.setattr(ocr_mod, "_needs_onednn_off", lambda: False)
    # 2.x: show_log first, plain constructor when rejected
    monkeypatch.setitem(sys.modules, "paddleocr", types.SimpleNamespace(PaddleOCR=FakePaddleOCR, __version__="2.10.0"))
    ocr_mod.new_paddle_ocr()
    assert calls == [{"lang": "en", "show_log": False}, {"lang": "en"}]

    # 3.x (ADR-039 P1-5): lean mobile det+rec pipeline, never show_log;
    # plain constructor when an older 3.x rejects the model-name kwargs
    calls.clear()

    class Fake3:
        def __init__(self, **kw):
            calls.append(kw)
            if "text_detection_model_name" in kw:
                raise TypeError("unexpected keyword")
    monkeypatch.setitem(sys.modules, "paddleocr", types.SimpleNamespace(PaddleOCR=Fake3, __version__="3.4.1"))
    ocr_mod.new_paddle_ocr()
    assert "show_log" not in calls[0]
    assert calls[0]["text_detection_model_name"] == "PP-OCRv5_mobile_det"
    assert calls[0]["text_recognition_model_name"] == "en_PP-OCRv5_mobile_rec"
    assert calls[0]["use_doc_unwarping"] is False
    assert calls[-1] == {"lang": "en"}


def test_ocr_service_and_ocr_region_use_parser(monkeypatch):
    from stages.s2_verify import ocr as ocr_mod
    from stages.s2_verify.ocr_service import OCRService

    class V2:
        def ocr(self, img):
            return [[[BOX, ("Jane Doe", 0.98)]]]
    monkeypatch.setattr(ocr_mod, "_ocr_singleton", V2())
    monkeypatch.setattr(OCRService, "_model", V2())
    img = np.full((200, 300, 3), 255, np.uint8)
    boxes = OCRService().batch_ocr_page(img, [([0, 0, 50, 50], "x")], 0)
    assert [b.text for b in boxes] == ["Jane Doe"]
    assert [b.text for b in ocr_mod.ocr_region(img, [0, 0, 100, 100], 0)] == ["Jane Doe"]


# ---------------------------------------------------------------------------
# P0-2 / P0-3: same-page line-vs-word matching; OCR coverage
# ---------------------------------------------------------------------------
import pymupdf  # noqa: E402

from tests.conftest import pdf_bytes  # noqa: E402

PAGE_TEXTS = [
    [("Jane Doe Senior Engineer", (72, 72, 400, 90)), ("Experience at Acme Corp", (72, 110, 400, 126))],
    [("Skills Python Docker SQL", (72, 72, 400, 90)), ("Education Rennes University", (72, 110, 400, 126))],
    [("Projects Search Engine", (72, 72, 400, 90)), ("Awards Hackathon Winner", (72, 110, 400, 126))],
]


def _multi_page_pdf(n):
    return pdf_bytes([{"texts": [{"text": t, "bbox": b, "size": 11} for t, b in PAGE_TEXTS[i]]} for i in range(n)])


def _line_ocr_from(doc, pages_ocred, calls):
    """Fake OCR returning LINE-level boxes read from the PDF's own text lines."""
    from stages.s2_verify.ocr import OcrBox

    def fake(self, image_rgb, regions, page):
        calls.append(page)
        if page not in pages_ocred:
            return []
        out = []
        for block in doc[page].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = " ".join(s["text"] for s in line["spans"]).strip()
                if text:
                    out.append(OcrBox(page=page, bbox=[round(v, 2) for v in line["bbox"]], text=text, confidence=0.99))
        return out
    return fake


def _patch_ocr(monkeypatch, doc, pages, calls):
    """Patch both OCR entry points: batch (sync gate) and per-region (async)."""
    import stages.s2_verify.ocr as ocr_mod
    from stages.s2_verify.ocr_service import OCRService
    fake = _line_ocr_from(doc, pages, calls)
    # These tests cover the full-page / audit-page OCR path (W4 + the
    # ocr_audit_min_one_page fallback). Pin it: with PaddleOCR installed the
    # tiered witness (ADR-042) would otherwise take the born-digital pages.
    from app.config import config as _cfg
    monkeypatch.setattr(_cfg, "ocr_tiered_witness", False)
    monkeypatch.setattr(OCRService, "batch_ocr_page", fake)
    monkeypatch.setattr(ocr_mod, "ocr_region", lambda img, region, page: fake(None, img, [(region, "r")], page))


@pytest.mark.parametrize("runner", ["sync", "async"])
def test_line_level_ocr_two_pages_clean(runner, monkeypatch):
    import stages.s2_verify as s2
    from stages.s2_verify.ocr_service import OCRService
    data = _multi_page_pdf(2)
    doc = pymupdf.open(stream=data, filetype="pdf")
    calls = []
    _patch_ocr(monkeypatch, doc, {0, 1}, calls)
    monkeypatch.setattr(s2, "_audit_sample", lambda sha, n: set(range(n)))
    import stages.s2_verify.ocr_gate as gate
    monkeypatch.setattr(gate, "_audit_sample", lambda sha, n: set(range(n)))
    if runner == "sync":
        res = s2.verify_pages(doc, "sha-2p", s2.config)
    else:
        res = asyncio.run(s2.verify_pages_async(doc, "sha-2p", s2.config))
    _pr, _flags, matched, ocr_only, clean_text, verdict, *_ = res
    assert sorted(set(calls)) == [0, 1]
    assert verdict.status == "CLEAN", verdict.reasons
    assert matched and all(w.classification == "CORROBORATED" for w in matched)
    assert ocr_only == []  # every OCR token covered by a text-layer word
    for t, _ in PAGE_TEXTS[0] + PAGE_TEXTS[1]:
        assert t in clean_text


def test_no_cross_page_corroboration():
    from stages.s2_verify.verdict_engine import classify_text_layer
    from stages.s2_verify.ocr import OcrBox
    words = [{"word_id": "w1", "page": 1, "bbox": [72, 72, 120, 90], "text": "Python", "visible": True, "flags": []}]
    ocr = [OcrBox(page=0, bbox=[70, 70, 400, 92], text="Python Docker", confidence=0.99)]
    matched, unmatched = classify_text_layer(words, ocr, ocr_available_pages={0, 1})
    assert matched[0].classification == "TEXT_SOURCE"   # page-0 box never corroborates page 1
    assert unmatched == ocr


def test_line_partly_matched_leaves_remaining_tokens_ocr_only():
    from stages.s2_verify.verdict_engine import classify_text_layer
    from stages.s2_verify.ocr import OcrBox
    words = [{"word_id": "w1", "page": 0, "bbox": [72, 72, 110, 90], "text": "Python", "visible": True, "flags": []}]
    ocr = [OcrBox(page=0, bbox=[70, 70, 300, 92], text="Python Kubernetes", confidence=0.9)]
    matched, unmatched = classify_text_layer(words, ocr, ocr_available_pages={0})
    assert matched[0].classification == "CORROBORATED"
    assert [u.text for u in unmatched] == ["Kubernetes"]


def test_word_inside_line_with_different_text_is_mismatch():
    from stages.s2_verify.verdict_engine import classify_text_layer
    from stages.s2_verify.ocr import OcrBox
    words = [{"word_id": "w1", "page": 0, "bbox": [72, 72, 110, 90], "text": "Kubernetes", "visible": True, "flags": []}]
    ocr = [OcrBox(page=0, bbox=[70, 70, 300, 92], text="Python Docker", confidence=0.9)]
    matched, _ = classify_text_layer(words, ocr, ocr_available_pages={0})
    assert matched[0].classification == "UNCORROBORATED_TEXT_MISMATCH"


@pytest.mark.parametrize("runner", ["sync", "async"])
def test_only_audit_page_ocred_others_not_text_source(runner, monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_gate as gate
    from stages.s2_verify.ocr_service import OCRService
    data = _multi_page_pdf(3)
    doc = pymupdf.open(stream=data, filetype="pdf")
    calls = []
    _patch_ocr(monkeypatch, doc, {1}, calls)
    monkeypatch.setattr(s2, "_audit_sample", lambda sha, n: {1})
    monkeypatch.setattr(gate, "_audit_sample", lambda sha, n: {1})
    if runner == "sync":
        res = s2.verify_pages(doc, "sha-3p", s2.config)
    else:
        res = asyncio.run(s2.verify_pages_async(doc, "sha-3p", s2.config))
    _pr, _flags, matched, _ocr_only, _ct, verdict, *_ = res
    assert set(calls) == {1}
    assert verdict.status == "CLEAN", verdict.reasons
    assert not any(w.classification == "TEXT_SOURCE" for w in matched)
    assert all(w.classification == "CORROBORATED" for w in matched if w.page == 1)


def test_region_only_ocr_words_outside_region_are_trusted():
    from stages.s2_verify.verdict_engine import classify_text_layer
    words = [
        {"word_id": "in", "page": 0, "bbox": [72, 72, 110, 90], "text": "Inside", "visible": True, "flags": []},
        {"word_id": "out", "page": 0, "bbox": [72, 300, 110, 318], "text": "Outside", "visible": True, "flags": []},
    ]
    matched, _ = classify_text_layer(words, [], ocr_available_pages={0}, ocr_regions={0: [[60, 60, 200, 100]]})
    cls = {w.word_id: w.classification for w in matched}
    assert cls == {"in": "TEXT_SOURCE", "out": "CORROBORATED"}


# Real-OCR patterns seen on the CV corpus (line-level PaddleOCR output)
def _cls(words, lines, **kw):
    from stages.s2_verify.verdict_engine import classify_text_layer
    from stages.s2_verify.ocr import OcrBox
    ocr = [OcrBox(page=0, bbox=b, text=t, confidence=0.9) for t, b in lines]
    ws = [{"word_id": f"w{i}", "page": 0, "bbox": b, "text": t, "visible": True, "flags": [], "font": f}
          for i, (t, b, f) in enumerate(words)]
    matched, unmatched = classify_text_layer(ws, ocr, ocr_available_pages={0}, **kw)
    return [m.classification for m in matched], [u.text for u in unmatched]


def test_latex_accents_curly_quotes_and_confusables_corroborate():
    line = ("Aout 2023 : Stage d'observation a l'Universite AI CI/CD", [50, 100, 560, 114])
    words = [("Aoˆut", [52, 101, 80, 113], "CMR10"), ("d’observation", [170, 101, 240, 113], "CMR10"),
             ("`a", [245, 101, 252, 113], "CMR10"), ("Al", [400, 101, 412, 113], "CMR10")]
    cls, _ = _cls(words, [(line[0].replace(" AI ", " Al "), line[1])])
    assert cls == ["CORROBORATED"] * 4


def test_icon_font_and_bullets_are_icon_glyphs_not_findings():
    cls, left = _cls([("½", [66, 104, 72, 114], "FontAwesome"), ("—", [37, 200, 48, 210], "CMR10"),
                      ("Toulouse", [80, 104, 130, 114], "CMR10")],
                     [("Toulouse", [78, 103, 132, 115])])
    assert cls == ["ICON_GLYPH", "ICON_GLYPH", "CORROBORATED"]
    assert left == []


def test_glued_ocr_token_covers_several_words():
    cls, left = _cls([("Linkedin", [142, 89, 174, 97], "Lato"), ("Youtube", [189, 89, 221, 97], "Lato")],
                     [("inLinkedinYoutube", [134, 87, 228, 98])])
    assert cls == ["CORROBORATED", "CORROBORATED"]


def test_letter_spaced_heading_corroborated_and_consumed():
    letters = "DIPLOMES"
    words = [(c, [60 + 14 * i, 300, 68 + 14 * i, 312], "Lato-Bold") for i, c in enumerate(letters)]
    cls, left = _cls(words, [("DIPLOMES", [58, 299, 172, 313])])
    assert cls == ["CORROBORATED"] * len(letters)
    assert left == []


def test_french_elision_matches():
    cls, _ = _cls([("l’", [221, 144, 228, 154], "SSP"), ("Universite", [229, 144, 280, 154], "SSP")],
                  [("a I'Universite de Rennes", [200, 142, 330, 155])])
    assert cls == ["CORROBORATED", "CORROBORATED"]


def test_short_word_prefers_exact_token_over_containment():
    cls, left = _cls([("developper", [100, 50, 160, 60], "F"), ("de", [165, 50, 177, 60], "F")],
                     [("developper de", [98, 49, 180, 61])])
    assert cls == ["CORROBORATED", "CORROBORATED"]
    assert left == []


def test_second_look_recovers_missed_line(monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr as ocr_mod
    from stages.s2_verify.ocr import OcrBox
    words = [{"word_id": "w0", "page": 0, "bbox": [48, 738, 81, 750], "text": "PhD,", "visible": True, "flags": []},
             {"word_id": "w1", "page": 0, "bbox": [81, 738, 115, 750], "text": "Artificial", "visible": True, "flags": []}]
    crops = []

    def fake_region(img, region, page):
        crops.append(region)
        return [OcrBox(page=page, bbox=[47, 737, 120, 750], text="PhD, Artificial", confidence=0.9)]
    monkeypatch.setattr(ocr_mod, "ocr_region", fake_region)
    texts = []
    m, _ = s2.classify_with_second_look(words, [], {0: np.zeros((10, 10, 3), np.uint8)}, {0}, {}, s2.config, texts)
    assert [w.classification for w in m] == ["CORROBORATED", "CORROBORATED"]
    assert len(crops) == 1 and texts == ["PhD, Artificial"]  # injection scan sees second-look text
    monkeypatch.setattr(s2.config, "ocr_second_look_enabled", False)
    m, _ = s2.classify_with_second_look(words, [], {0: np.zeros((10, 10, 3), np.uint8)}, {0}, {}, s2.config, [])
    assert [w.classification for w in m] == ["TEXT_SOURCE", "TEXT_SOURCE"]


def test_real_mismatch_still_detected_under_folding():
    cls, _ = _cls([("Kubernetes", [100, 50, 160, 60], "F")], [("Terraform", [98, 49, 165, 61])])
    assert cls == ["UNCORROBORATED_TEXT_MISMATCH"]


# ---------------------------------------------------------------------------
# P1-4 / P1-5: dates never come from phones, emails, URLs or product names
# ---------------------------------------------------------------------------
from stages.s4_structure import extract_structure  # noqa: E402

AS_OF_2025 = 1735689600  # 2025-01-01


def _words(text):
    recs, wid, y = [], 0, 72.0
    for line in text.splitlines():
        x = 72.0
        for w in line.split():
            recs.append(WordRecord(word_id=f"w{wid}", page=1, bbox=[x, y, x + 6 * len(w), y + 10],
                                   text=w, source="text_layer", visible=True))
            x += 6 * len(w) + 5
            wid += 1
        y += 14.0
    return recs


def _st(text, **kw):
    return extract_structure(text, _words(text), track="resume", uploaded_at=AS_OF_2025, **kw)


def test_phone_number_is_not_a_date_range():
    res = _st("Contact\n+33 6 1234-5678\nExperience\nAcme 2019 - 2021\n")
    raws = [d.raw_text for d in res.date_intervals]
    assert not any("1234" in r or "5678" in r for r in raws), raws
    assert "R8_DATE_IN_FUTURE" not in res.rule_flags
    assert ("2019-01-01", "2021-01-01") in {(d.start, d.end) for d in res.date_intervals}
    phones = [f.value for f in res.fields if f.name == "phone"]
    assert phones == ["+33 6 1234-5678"]  # the year range is not a phone either


def test_year_only_values_bounded():
    res = _st("Experience\nRef 1234 - 5678\nBuild 2040 - 2045\nAcme 2018 - 2031\n")
    pairs = {(d.start, d.end) for d in res.date_intervals}
    assert ("2018-01-01", "2031-01-01") in pairs          # as_of 2025 + 6 = 2031 allowed
    assert not any(p[0] and p[0].startswith(("1234", "2040")) for p in pairs)


def test_email_and_url_digits_are_not_dates():
    res = _st("Contact\njane2019-2021@mail.com https://site.io/2019-2021\n")
    assert res.date_intervals == []


@pytest.mark.parametrize("text", ["Engineer 2019", "Windows 2019", "Office 2016"])
def test_product_names_are_not_dates(text):
    res = _st(f"Skills\n{text}\n")
    assert res.date_intervals == []
    assert not any(f.name.startswith("date") for f in res.fields)


def test_real_month_year_kept():
    res = _st("Experience\nJoined March 2020\nDepuis Mai 2021\n")
    starts = {d.start for d in res.date_intervals}
    assert {"2020-03-01", "2021-05-01"} <= starts


# ---------------------------------------------------------------------------
# P1-6: async path does not block the loop; same report_hash as sync
# ---------------------------------------------------------------------------
def test_async_does_not_block_event_loop_and_matches_sync(clean_pdf, monkeypatch):
    import time
    import app.pipeline as pl
    real_intake = pl.intake

    def slow_intake(*a, **k):
        time.sleep(0.5)  # blocking work inside the engine (intake)
        return real_intake(*a, **k)
    monkeypatch.setattr(pl, "intake", slow_intake)
    sync_out = pl.run_phase1(clean_pdf, "r.pdf", "u-loop")

    async def main():
        ticks = 0
        stop = asyncio.Event()

        async def heartbeat():
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0.02)
        hb = asyncio.create_task(heartbeat())
        out = await pl.run_phase1_async(clean_pdf, "r.pdf", "u-loop")
        stop.set()
        await hb
        return out, ticks
    out, ticks = asyncio.run(main())
    assert ticks >= 15, ticks  # ~0.5s of intake would give 0-1 ticks if the loop were blocked
    assert out.report_hash == sync_out.report_hash


# ---------------------------------------------------------------------------
# P1-7: every terminal output is audited exactly once
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("runner", ["sync", "async"])
@pytest.mark.parametrize("target", ["verify", "post_gate"])
def test_stage2_and_post_gate_failures_audited_once(target, runner, clean_pdf, monkeypatch):
    import app.pipeline as pl
    audits = []
    monkeypatch.setattr(pl, "audit_insert", lambda uid, sha, tier, rules, payload=None: audits.append((tier, rules)))

    def boom(*a, **k):
        raise RuntimeError("down")

    async def aboom(*a, **k):
        raise RuntimeError("down")
    if target == "verify":
        monkeypatch.setattr(pl, "verify_pages", boom)
        monkeypatch.setattr(pl, "verify_pages_async", aboom)
    else:
        monkeypatch.setattr(pl, "govern_post", boom)
    out = pl.run_phase1(clean_pdf, "r.pdf", "u") if runner == "sync" else asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u"))
    assert out.verdict.status == "FAILED"
    assert audits == [("FAILED", ["PIPELINE_ERROR"])]


# ---------------------------------------------------------------------------
# P2-8: multi-word fields link all their words
# ---------------------------------------------------------------------------
def test_phone_links_all_four_words_with_union_bbox():
    res = _st("Contact\n+1 555 123 4567\n")
    phone = next(f for f in res.fields if f.name == "phone")
    assert phone.value == "+1 555 123 4567"
    assert len(phone.word_ids) == 4
    words = {w.word_id: w for w in _words("Contact\n+1 555 123 4567\n")}
    boxes = [words[w].bbox for w in phone.word_ids]
    assert phone.bbox == [min(b[0] for b in boxes), min(b[1] for b in boxes),
                          max(b[2] for b in boxes), max(b[3] for b in boxes)]


def test_date_range_links_start_and_end_words():
    res = _st("Experience\nJan 2020 - Jun 2021\n")
    di = next(d for d in res.date_intervals if d.start == "2020-01-01")
    assert len(di.word_ids) == 4  # Jan, 2020, Jun, 2021


def test_word_index_find_keeps_signature():
    from stages.s4_structure import WordIndex
    idx = WordIndex(_words("Jan 2020\n"))
    wid, bbox = idx.lookup("Jan 2020")
    assert isinstance(wid, str) and len(bbox) == 4
    ids, _ = idx.lookup_all("Jan 2020")
    assert len(ids) == 2


# ---------------------------------------------------------------------------
# P2-9: canonical seal recipe; L1 passes on every terminal outcome
# ---------------------------------------------------------------------------
def _raise_down(*a, **k):
    raise RuntimeError("down")


class _NotLatest:
    def is_latest_version(self, sha, seq):
        return False


def _outcomes(request, monkeypatch):
    import app.pipeline as pl
    import stages.s3_govern as s3
    outs = {}
    outs["clean"] = pl.run_phase1(request.getfixturevalue("clean_pdf"), "r.pdf", "u")
    outs["review_txt"] = pl.run_phase1(b"Jane Doe\n\nSkills\nPython, SQL, Docker\n", "r.txt", "u")
    outs["blocked"] = pl.run_phase1(request.getfixturevalue("javascript_pdf"), "x.pdf", "u")
    outs["rejected"] = pl.run_phase1(request.getfixturevalue("corrupt_pdf"), "x.pdf", "u")
    outs["quarantine_s2"] = pl.run_phase1(request.getfixturevalue("injection_visible_pdf"), "x.pdf", "u")
    with monkeypatch.context() as m:
        m.setattr(pl, "verify_pages", _raise_down)
        outs["failed"] = pl.run_phase1(request.getfixturevalue("clean_pdf"), "r.pdf", "u")
    with monkeypatch.context() as m:
        m.setattr(s3, "get_version_service", lambda cfg: _NotLatest())
        outs["superseded"] = pl.run_phase1(request.getfixturevalue("clean_pdf"), "r.pdf", "u")
    return outs


def test_l1_passes_on_every_terminal_outcome_and_detects_tampering(request, monkeypatch):
    from app.verifier import verify_l1_integrity
    outs = _outcomes(request, monkeypatch)
    statuses = {k: o.verdict.status for k, o in outs.items()}
    assert {"CLEAN", "REVIEW", "QUARANTINE", "FAILED", "SUPERSEDED"} <= set(statuses.values()), statuses
    for name, out in outs.items():
        res = verify_l1_integrity(out)
        assert res.passed, (name, res.detail)
        t = out.model_copy(deep=True)
        t.verdict.reasons = list(t.verdict.reasons) + ["tampered"]
        assert not verify_l1_integrity(t).passed, name


def _legacy_failed(version):
    import hashlib
    from app.pipeline import _failed_output, json_dumps
    from app.seal import seal_fields
    out = _failed_output("sha", "old", {})
    out.versions = {"pipeline_version": version, "rules_version": "1.0.0"}
    # a genuinely old row was hashed by the old model: no 1.2.0 fields (ADR-040)
    from app.verifier import V12_FIELDS, V13_FIELDS, V14_FIELDS
    out.report_hash = hashlib.sha256(json_dumps(out.model_dump(exclude=V12_FIELDS | V13_FIELDS | V14_FIELDS)).encode()).hexdigest()
    out.signature = seal_fields(out.report_hash, "", out.versions)
    return out


def test_legacy_seal_accepted_only_for_old_pipeline_versions():
    from app.verifier import verify_l1_integrity
    assert verify_l1_integrity(_legacy_failed("1.0.0")).passed       # old rows keep verifying
    assert not verify_l1_integrity(_legacy_failed("1.1.0")).passed   # new rows need the canonical recipe


# ---------------------------------------------------------------------------
# P2-10: structure feed lift is logged (through the real kind validation)
# ---------------------------------------------------------------------------
def test_structure_feed_lift_logs_event(monkeypatch):
    import app.pipeline as pl
    import app.log as log_mod
    from types import SimpleNamespace
    from app.schemas import Verdict, ManipulationFlag
    events = []

    def recording(kind, payload, *a, **k):
        if kind not in log_mod.LOG_ENTRY_KINDS:  # same validation as the real log
            raise ValueError(f"invalid log entry kind: {kind}")
        events.append((kind, payload))
    monkeypatch.setattr(pl, "append_log", recording)
    monkeypatch.setattr(pl.config, "structure_flags_feed_verdict", True)
    mf = ManipulationFlag(flag_id="M3_OVERLAPPING_BBOX", rule_id="M3_OVERLAPPING_BBOX", evidence="e", severity="High")
    sr = SimpleNamespace(manipulation_flags=[mf], rule_flags=["R9_END_BEFORE_START"])
    v, _ = pl._apply_structure_feed(Verdict(status="CLEAN", score=0.0), None, sr, [], upload_id="u-feed", sha256="sha-feed")
    assert v.status == "REVIEW"
    assert events == [("STRUCTURE_FEED", {"upload_id": "u-feed", "sha256": "sha-feed", "from": "CLEAN",
                                          "to": "REVIEW", "rules": ["M3_OVERLAPPING_BBOX", "R9_END_BEFORE_START"]})]
    events.clear()
    pl._apply_structure_feed(Verdict(status="REVIEW", score=2.0), None, sr, [], upload_id="u", sha256="s")
    assert events == []  # no lift, no event


def test_all_emitted_log_kinds_are_registered():
    import pathlib
    import re
    from app.log import LOG_ENTRY_KINDS
    emitted = set()
    for path in list(pathlib.Path("app").glob("*.py")) + list(pathlib.Path("stages").rglob("*.py")):
        emitted |= set(re.findall(r'append_log\("([A-Z_]+)"', path.read_text(encoding="utf-8")))
    assert emitted and emitted <= LOG_ENTRY_KINDS, emitted - LOG_ENTRY_KINDS


# ---------------------------------------------------------------------------
# P2-11: hardening
# ---------------------------------------------------------------------------
def test_extract_structure_accepts_raw_ocr_boxes():
    from stages.s2_verify.ocr import OcrBox
    boxes = [OcrBox(page=0, bbox=[72, 100, 160, 112], text="Experience", confidence=0.9),
             OcrBox(page=0, bbox=[72, 120, 200, 132], text="Python developer", confidence=0.9)]
    res = extract_structure("Experience\nPython developer\n", boxes, flag_records=boxes)
    assert any(s.name == "experience" for s in res.sections)


def _wbox(wid, b, page=1):
    return WordRecord(word_id=wid, page=page, bbox=b, text="x", source="t", visible=True)


def test_f3_same_line_min_overlap_only():
    from stages.s4_structure import _has_f3_overlap
    assert not _has_f3_overlap([_wbox("a", [0, 0, 50, 10]), _wbox("b", [49, 0, 90, 10])])          # kerning touch
    assert not _has_f3_overlap([_wbox("a", [0, 0, 50, 10]), _wbox("b", [0, 0, 50, 10], page=2)])   # other page
    assert not _has_f3_overlap([_wbox("a", [0, 0, 50, 10]), _wbox("b", [10, 40, 40, 50])])         # other line
    assert _has_f3_overlap([_wbox("a", [0, 0, 50, 10]), _wbox("b", [10, 1, 45, 11])])              # real overlap


def test_jd_aliases_satisfy_j1_j2():
    text = ("Missions\nLead the team daily and own delivery\nRequirements\n"
            "Python, SQL, Docker, Kubernetes, AWS, Terraform, Linux, Git, CI, CD, Agile\n")
    res = extract_structure(text, _words(text), track="job_description")
    names = {s.name for s in res.sections}
    assert {"experience", "skills"} <= names
    assert "J1_MISSING_REQUIREMENTS_SECTION" not in res.rule_flags
    assert "J2_MISSING_RESPONSIBILITIES" not in res.rule_flags


def test_pytest_testpaths_configured():
    import tomllib
    with open("pyproject.toml", "rb") as fh:
        data = tomllib.load(fh)
    assert data["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]
