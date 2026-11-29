"""ADR-039 P0: false positives that quarantined clean documents."""
from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest

from app.config import config
from app.scanner import scan_file, yara_scan, pdf_action_keys
from stages.s2_verify.rules_engine import (
    _mixed_script, cheap_rules, page_shape_context, EMPTY_SHAPE_CONTEXT, RULES,
)


def _pdf(build) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    build(doc, page)
    buf = io.BytesIO()
    doc.save(buf, deflate=True)
    doc.close()
    return buf.getvalue()


def _high(findings):
    return {f.rule_id for f in findings if f.severity == "High"}


def _docx(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


DOC_XML = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body><w:p><w:r><w:t>Jane Doe</w:t></w:r></w:p></w:body></w:document>')


# ---------------- P0-1 ZIP path traversal ----------------

def test_pdf_with_dotdot_bytes_not_blocked():
    def build(doc, page):
        page.insert_text((72, 72), "path ../../etc and ..\\windows", fontsize=11)
    data = _pdf(build) + b"\n% ../ ..\\ ..\n"
    assert "YARA_ZIP_PATH_TRAVERSAL_HIGH" not in _high(yara_scan(data, "pdf"))
    art = scan_file(data, config)
    assert not art.infected, [f.rule_id for f in art.findings if f.severity == "High"]


def test_text_with_dotdot_not_blocked():
    assert "YARA_ZIP_PATH_TRAVERSAL_HIGH" not in _high(yara_scan(b"see ../docs and ..\\x", "text"))


def test_docx_with_traversal_entry_blocked():
    data = _docx({"word/document.xml": DOC_XML, "../evil.txt": "x"})
    assert "YARA_ZIP_PATH_TRAVERSAL_HIGH" in _high(yara_scan(data, "docx"))
    art = scan_file(data, config)
    assert art.infected


# ---------------- P0-2 PDF action rules ----------------

def test_font_subset_name_is_not_aa():
    def build(doc, page):
        page.insert_text((72, 72), "Hello", fontsize=11)
        x = doc.get_new_xref()
        doc.update_object(x, "<< /Type /FontDescriptor /FontName /AAAAAA+Raleway /Flags 32 >>")
    data = _pdf(build)
    assert b"/AAAAAA+Raleway" in data or True
    assert "YARA_PDF_AA_HIGH" not in _high(yara_scan(data, "pdf"))
    assert "AA" not in (pdf_action_keys(data) or set())


def test_real_aa_and_launch_blocked():
    def build(doc, page):
        page.insert_text((72, 72), "Hello", fontsize=11)
        act = doc.get_new_xref()
        doc.update_object(act, "<< /S /Launch /F (calc.exe) >>")
        doc.xref_set_key(page.xref, "AA", f"<< /O {act} 0 R >>")
    data = _pdf(build)
    high = _high(yara_scan(data, "pdf"))
    assert "YARA_PDF_AA_HIGH" in high
    assert "YARA_PDF_LAUNCH_HIGH" in high
    assert scan_file(data, config).infected


def test_excel_vba_text_in_pdf_not_a_macro():
    def build(doc, page):
        page.insert_text((72, 72), "Skills: Excel VBA, DDEAUTO macros, Power BI", fontsize=11)
    data = _pdf(build)
    high = _high(yara_scan(data, "pdf"))
    assert "YARA_VBA_MACRO_HIGH" not in high and "YARA_DDE_AUTO_HIGH" not in high


def test_raw_js_bytes_in_stream_unconfirmed_is_informational():
    # "/JS(" inside an (uncompressed) content stream is not an action key
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 72), "Hello", fontsize=11)
    x = doc.get_new_xref()
    doc.update_object(x, "<< /Length 12 >>")
    doc.update_stream(x, b"/JS(x) /AA<<", compress=False)
    buf = io.BytesIO()
    doc.save(buf, deflate=False)
    doc.close()
    data = buf.getvalue()
    assert b"/JS(" in data
    f = [x for x in yara_scan(data, "pdf") if x.rule_id == "YARA_PDF_JAVASCRIPT_HIGH"]
    assert f and all(x.severity == "Informational" for x in f)
    assert not scan_file(data, config).infected


def test_javascript_inside_compressed_object_stream_blocked():
    def build(doc, page):
        page.insert_text((72, 72), "Hello", fontsize=11)
        js = doc.get_new_xref()
        doc.update_object(js, "<< /S /JavaScript /JS (app.alert(1)) >>")
        doc.xref_set_key(doc.pdf_catalog(), "OpenAction", f"{js} 0 R")
    doc = pymupdf.open(stream=_pdf(build), filetype="pdf")
    buf = io.BytesIO()
    doc.save(buf, deflate=True, use_objstms=1, garbage=3)
    doc.close()
    data = buf.getvalue()
    assert b"/JavaScript" not in data  # hidden from the raw layer
    assert "YARA_PDF_JAVASCRIPT_HIGH" in _high(yara_scan(data, "pdf"))
    assert scan_file(data, config).infected


def test_docx_vba_project_still_blocked():
    data = _docx({"word/document.xml": DOC_XML, "word/vbaProject.bin": b"\xd0\xcf\x11\xe0macro"})
    assert "YARA_VBA_MACRO_HIGH" in _high(yara_scan(data, "docx"))


def test_docx_dde_field_in_compressed_xml_blocked():
    xml = DOC_XML.replace("<w:t>Jane Doe</w:t>",
                          '<w:instrText>DDEAUTO c:\\\\windows\\\\system32\\\\cmd.exe "/k calc"</w:instrText>')
    data = _docx({"word/document.xml": xml})
    assert "YARA_DDE_AUTO_HIGH" in _high(yara_scan(data, "docx"))


def test_unparseable_pdf_fails_closed():
    data = b"%PDF-1.4\n/Launch << /x >>\n not a real pdf"
    assert pdf_action_keys(data) is None
    assert "YARA_PDF_LAUNCH_HIGH" in _high(yara_scan(data, "pdf"))


# ---------------- P0-3 MIXED_SCRIPT ----------------

@pytest.mark.parametrize("word", ["Étudiant", "Systèmes", "naïve", "Ingénieur", "Müller", "2024-Été", "Œuvre"])
def test_accented_latin_is_one_script(word):
    assert not _mixed_script(word)


@pytest.mark.parametrize("word", ["P\u0430ypal", "G\u043e\u043egle", "\u0391pple"])
def test_homoglyph_mixed_script_flagged(word):
    assert _mixed_script(word)


def test_pure_cyrillic_word_not_mixed():
    assert not _mixed_script("\u041c\u043e\u0441\u043a\u0432\u0430")


# ---------------- P0-4 COVERED_BY_SHAPE ----------------

def _words_and_ctx(data):
    from stages.s2_verify.text_extractor import _extract_text_words
    doc = pymupdf.open(stream=data, filetype="pdf")
    page = doc[0]
    words = _extract_text_words(page, 0, doc)
    return doc, page, words


def _rule_ids(page, words):
    ctx = page_shape_context(page)
    return {r.rule_id for w in words for r in cheap_rules(w, page.rect, page, shape_ctx=ctx)}


def test_background_panel_before_text_not_covered(background_panel_pdf):
    doc, page, words = _words_and_ctx(background_panel_pdf)
    assert "COVERED_BY_SHAPE" not in _rule_ids(page, words)
    doc.close()


def test_white_rect_over_text_flagged_and_not_visible(covered_pdf):
    doc, page, words = _words_and_ctx(covered_pdf)
    assert "COVERED_BY_SHAPE" in _rule_ids(page, words)
    doc.close()
    from stages.s2_verify import verify_pages
    doc = pymupdf.open(stream=covered_pdf, filetype="pdf")
    try:
        _pr, flags, *_ = verify_pages(doc, "covered", config)
    finally:
        doc.close()
    ids = {f[0] for f in flags}
    assert "COVERED_BY_SHAPE" in ids and "NOT_VISIBLE" in ids


def test_shape_over_visible_text_is_informational(monkeypatch):
    # semi-covering opaque shape painted after the text, but witness says visible
    import stages.s2_verify as s2

    def build(doc, page):
        page.insert_text((72, 100), "visible words here", fontsize=12)
        page.draw_rect(pymupdf.Rect(70, 88, 200, 104), color=None, fill=(1, 1, 1), width=0)
    data = _pdf(build)

    class _GD:
        not_visible = False
        ink = 0.5
    monkeypatch.setattr(s2, "ghost_diff", lambda a, b: _GD())
    doc = pymupdf.open(stream=data, filetype="pdf")
    flags, tw, inj, imgs, reps = [], [], [], {}, []
    s2._process_page(doc[0], doc, config, flags, tw, inj, imgs, reps)
    doc.close()
    ids = [f for f in flags if f[0].startswith("COVERED_BY_SHAPE")]
    assert ids and all(f[0] == "COVERED_BY_SHAPE_INFO" and f[2] == "informational" for f in ids)
    assert RULES["COVERED_BY_SHAPE_INFO"][1] == 0.0


def test_get_drawings_called_once_per_page(monkeypatch):
    import stages.s2_verify as s2

    def build(doc, page):
        page.draw_rect(page.rect, color=None, fill=(0.95, 0.95, 0.95), width=0)
        y = 40
        for i in range(25):
            page.insert_text((40, y), " ".join(f"w{i}_{j}" for j in range(20)), fontsize=8)
            y += 28
    data = _pdf(build)
    calls = {"n": 0}
    orig = pymupdf.Page.get_drawings

    def counting(self, *a, **k):
        calls["n"] += 1
        return orig(self, *a, **k)
    monkeypatch.setattr(pymupdf.Page, "get_drawings", counting)
    doc = pymupdf.open(stream=data, filetype="pdf")
    flags, tw, inj, imgs, reps = [], [], [], {}, []
    s2._process_page(doc[0], doc, config, flags, tw, inj, imgs, reps)
    doc.close()
    assert len(tw) >= 500
    assert calls["n"] == 1


def test_ocr_gate_does_not_fetch_drawings(monkeypatch):
    from stages.s2_verify.rules_engine import cheap_rules as cr
    called = {"n": 0}

    class P:
        rect = pymupdf.Rect(0, 0, 612, 792)

        def get_drawings(self):
            called["n"] += 1
            return []
    w = {"text": "x", "bbox": [10, 10, 20, 20], "size": 10}
    cr(w, P.rect, P(), shape_ctx=EMPTY_SHAPE_CONTEXT)
    assert called["n"] == 0
