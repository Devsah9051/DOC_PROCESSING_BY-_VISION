"""ADR-042 Phase B: tiered witness W2/W3/W4 (service-level fakes; no real OCR)."""
from __future__ import annotations

import io

import numpy as np
import pymupdf
import pytest

from app.config import config
from stages.s2_verify.ocr import OcrBox, OcrUnavailable


def _pdf(lines, pages=1) -> bytes:
    doc = pymupdf.open()
    for p in range(pages):
        page = doc.new_page(width=612, height=792)
        y = 80
        for text in lines:
            page.insert_text((72, y), text, fontsize=11)
            y += 20
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


class FakeOCR:
    """Service-level fake: detection boxes = one box per text line of the page
    image; recognition returns the text a test chooses per crop."""

    def __init__(self, det_by_page=None, reader=None, fail=False):
        self.det_calls = 0
        self.rec_crops = 0
        self.full_calls = 0
        self.det_by_page = det_by_page
        self.reader = reader or (lambda i: "")
        self.fail = fail

    def detect_text(self, img):
        self.det_calls += 1
        if self.fail:
            raise OcrUnavailable("down")
        return self.det_by_page(self.det_calls - 1) if self.det_by_page else []

    def recognize_crops(self, crops):
        if self.fail:
            raise OcrUnavailable("down")
        out = [(self.reader(self.rec_crops + i), 0.99) for i in range(len(crops))]
        self.rec_crops += len(crops)
        return out

    def batch_ocr_page(self, img, regions, pno):
        self.full_calls += 1
        return []

    def _check_circuit(self):
        return True


def _words(pdf):
    from stages.s2_verify.text_extractor import _extract_text_words
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    ws = []
    for p in doc:
        ws += _extract_text_words(p, p.number, doc)
    doc.close()
    for w in ws:
        w.setdefault("visible", True)
    return ws


def test_w3_selects_flagged_unboxed_nv_and_k_sample():
    from stages.s2_verify.witness_tiers import run_tiers
    pdf = _pdf([f"line number {i} with words" for i in range(20)])
    words = _words(pdf)
    # every line boxed except line 3
    boxes = []
    for i in range(20):
        if i == 3:
            continue
        ws = [w for w in words if w["text"] == str(i)]
        y = ws[0]["bbox"]
        boxes.append([60, y[1] - 1, 300, y[3] + 1])
    words[0]["flags"].append("TINY_FONT")          # line 0 flagged (a)
    nv = [w for w in words if w["text"] == "7"][0]
    nv["visible"] = False                           # line 7 W1 not visible (c)
    fake = FakeOCR(det_by_page=lambda i: boxes, reader=lambda i: "")
    img = np.zeros((1700, 1300, 3), dtype=np.uint8)
    tr = run_tiers(words, {0: img}, {0}, "sha-x", config, fake)
    assert fake.det_calls == 1
    k = config.ocr_sample_lines_per_page
    assert 3 <= tr.stats["lines_recognised"] <= 3 + k
    assert tr.stats["lines"] == 20 and tr.used_pages == {0}


def test_k_sample_is_deterministic_and_keyed():
    from stages.s2_verify.witness_tiers import _sample
    a = _sample("sha-1", 0, 40, 8)
    assert a == _sample("sha-1", 0, 40, 8) and len(a) == 8
    assert a != _sample("sha-2", 0, 40, 8)


def test_nv_confirmed_visible_when_w3_reads_word(monkeypatch):
    """B3: NOT_VISIBLE becomes a finding only if W3 cannot read the word."""
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc
    from stages.s2_verify.witness_tiers import run_tiers

    class GD:
        not_visible = True
        ink = 0.0
    monkeypatch.setattr(s2, "ghost_diff", lambda a, b: GD())  # W1 says every word is invisible
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"])
    fake = FakeOCR(det_by_page=lambda i: [[0, 0, 612, 792]],
                   reader=lambda i: ["Jane Doe Software Engineer", "Python SQL Docker Linux",
                                     "Acme Corp 2020 2023"][i % 3])
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: fake)
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        _pr, flags, matched, *_ = s2.verify_pages(doc, "sha-nv", config)
    finally:
        doc.close()
    ids = {f[0] for f in flags}
    assert "NOT_VISIBLE" not in ids and "NOT_VISIBLE_UNCONFIRMED" in ids
    assert all(w.visible for w in matched)


def test_nv_stays_a_finding_when_w3_cannot_read(monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc

    class GD:
        not_visible = True
        ink = 0.0
    monkeypatch.setattr(s2, "ghost_diff", lambda a, b: GD())
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"])
    fake = FakeOCR(det_by_page=lambda i: [[0, 0, 612, 792]], reader=lambda i: "")
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: fake)
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        _pr, flags, *_ = s2.verify_pages(doc, "sha-nv2", config)
    finally:
        doc.close()
    assert "NOT_VISIBLE" in {f[0] for f in flags}


def test_born_digital_page_skips_full_page_ocr(monkeypatch):
    """B4: W4 (full OCR) only runs for pages without enough text layer."""
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"])
    fake = FakeOCR(det_by_page=lambda i: [[0, 0, 612, 792]],
                   reader=lambda i: "")
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: fake)
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr(config, "ocr_audit_min_one_page", False)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        s2.verify_pages(doc, "sha-bd", config)
    finally:
        doc.close()
    assert fake.full_calls == 0 and fake.det_calls == 1


def test_scanned_page_still_gets_full_ocr(monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(50, 50, 500, 700), color=None, fill=(0.7, 0.7, 0.7))
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    fake = FakeOCR()
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: fake)
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    d = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    try:
        s2.verify_pages(d, "sha-scan", config)
    finally:
        d.close()
    assert fake.full_calls == 1 and fake.det_calls == 0


def test_tier_failure_records_ocr_unavailable_and_keeps_nv(monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc

    class GD:
        not_visible = True
        ink = 0.0
    monkeypatch.setattr(s2, "ghost_diff", lambda a, b: GD())
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"])
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: FakeOCR(fail=True))
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        _pr, flags, *_ = s2.verify_pages(doc, "sha-fail", config)
    finally:
        doc.close()
    ids = {f[0] for f in flags}
    assert "OCR_UNAVAILABLE" in ids and "NOT_VISIBLE" in ids  # unconfirmed negative stays (fail safe)


def test_sync_and_async_share_tier_results(monkeypatch):
    """B5: same tier code in both drivers -> identical clean_artifact_sha256."""
    import asyncio
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"] * 3)

    def reader(i):
        return ["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"][i % 3]
    monkeypatch.setattr(config, "ocr_tiered_witness", True)
    monkeypatch.setattr("stages.s2_verify.ocr.tiers_supported", lambda: True)
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: FakeOCR(det_by_page=lambda i: [[0, 0, 612, 792]], reader=reader))
    d = pymupdf.open(stream=pdf, filetype="pdf")
    sync = s2.verify_pages(d, "sha-sa", config)
    d.close()
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: FakeOCR(det_by_page=lambda i: [[0, 0, 612, 792]], reader=reader))
    d = pymupdf.open(stream=pdf, filetype="pdf")
    asy = asyncio.run(s2.verify_pages_async(d, "sha-sa", config))
    d.close()
    assert sync[8] == asy[8]
    assert [w.classification for w in sync[2]] == [w.classification for w in asy[2]]


def test_tiers_flag_off_restores_audit_page_full_ocr(monkeypatch):
    import stages.s2_verify as s2
    import stages.s2_verify.ocr_service as osvc
    pdf = _pdf(["Jane Doe Software Engineer", "Python SQL Docker Linux", "Acme Corp 2020 2023"])
    fake = FakeOCR()
    monkeypatch.setattr(osvc, "get_ocr_service", lambda: fake)
    monkeypatch.setattr(config, "ocr_tiered_witness", False)
    monkeypatch.setattr(config, "ocr_audit_min_one_page", True)
    d = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        s2.verify_pages(d, "sha-legacy", config)
    finally:
        d.close()
    assert fake.full_calls == 1 and fake.det_calls == 0
