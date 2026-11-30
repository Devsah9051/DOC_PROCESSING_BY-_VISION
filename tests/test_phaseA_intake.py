"""ADR-041 Phase A1: Stage 1 check order - the 20-case hostile-input table."""
from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest

from app.config import config
from stages.s1_intake import intake

CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
      'wordprocessingml.document.main+xml"/></Types>')
DOC = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
       '<w:p><w:r><w:t>Jane Doe Engineer</w:t></w:r></w:p></w:body></w:document>')


def _pdf(text="Jane Doe Software Engineer", pages=1, js_objstm=False, encrypt=False) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"{text} {i}", fontsize=11)
    if js_objstm:
        js = doc.get_new_xref()
        doc.update_object(js, "<< /S /JavaScript /JS (app.alert(1)) >>")
        doc.xref_set_key(doc.pdf_catalog(), "OpenAction", f"{js} 0 R")
    buf = io.BytesIO()
    kw = {"deflate": True}
    if js_objstm:
        kw.update(use_objstms=1, garbage=3)
    if encrypt:
        kw.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    doc.save(buf, **kw)
    doc.close()
    return buf.getvalue()


def _zip(entries: dict, compress=zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compress) as zf:
        for n, d in entries.items():
            zf.writestr(n, d)
    return buf.getvalue()


def _docx(**extra) -> bytes:
    return _zip({"[Content_Types].xml": CT, "word/document.xml": DOC, **extra})


VALID_PDF = _pdf()


def _cases():
    return [
        ("empty", b"", "cv.pdf", "REJECTED", "empty_file"),
        ("one_byte", b"x", "cv.pdf", "REJECTED", "empty_file"),
        ("text_named_pdf", b"Jane Doe Software Engineer with a long enough body.", "cv.pdf", "REJECTED", "type_mismatch"),
        ("pdf_named_docx", VALID_PDF, "cv.docx", "REJECTED", "type_mismatch"),
        ("pdf_named_exe", VALID_PDF, "cv.exe", "REJECTED", "unsupported_extension"),
        ("truncated_pdf", VALID_PDF[: len(VALID_PDF) // 3], "cv.pdf", "REJECTED", None),
        ("polyglot_pdf_zip", VALID_PDF + _docx(), "cv.pdf", "READY", None),
        ("encrypted_pdf", _pdf(encrypt=True), "cv.pdf", "REJECTED", "encrypted"),
        ("too_many_pages", _pdf(pages=config.max_pages + 1), "cv.pdf", "REJECTED", "too_many_pages"),
        ("too_big", b"%PDF-1.7\n" + b"0" * (config.max_bytes + 1), "cv.pdf", "REJECTED", "file_exceeds_max_bytes"),
        ("dotdot_filename", VALID_PDF, "../../etc/passwd.pdf", "READY", None),
        ("nul_filename", VALID_PDF, "cv\x00.pdf", "READY", None),
        ("js_in_object_stream", _pdf(js_objstm=True), "cv.pdf", "BLOCKED", None),
        ("zip_bomb", _docx(**{"word/media/pad.bin": b"\x00" * 30_000_000}), "cv.docx", "BLOCKED", "archive_bomb"),
        ("docx_dotdot_entry", _docx(**{"../evil.txt": "x"}), "cv.docx", "BLOCKED", "zip_path_traversal"),
        ("docx_vba", _docx(**{"word/vbaProject.bin": b"\xd0\xcf\x11\xe0 macro"}), "cv.docx", "BLOCKED", None),
        ("zip_not_docx", _zip({"readme.txt": "hello world " * 10}), "cv.docx", "REJECTED", "not_docx"),
        ("binary_txt", bytes(range(256)) * 4, "cv.txt", "REJECTED", "binary_text"),
        ("utf16_text", "Jane Doe\nSoftware Engineer\nPython, SQL".encode("utf-16"), "cv.txt", "READY", None),
        ("valid_pdf", VALID_PDF, "cv.pdf", "READY", None),
    ]


@pytest.mark.parametrize("name,data,filename,outcome,reason", _cases(), ids=[c[0] for c in _cases()])
def test_hostile_input_table(name, data, filename, outcome, reason):
    ctx = intake(data, filename, "u-hostile")
    try:
        assert ctx.outcome == outcome, (name, ctx.outcome, ctx.reason)
        if reason is not None:
            assert ctx.reason == reason, (name, ctx.reason)
    finally:
        if ctx.doc is not None:
            ctx.doc.close()


def test_hostile_table_has_20_cases():
    assert len(_cases()) == 20


def test_filename_reduced_to_basename_original_only_for_audit():
    ctx = intake(VALID_PDF, "C:\\Users\\x\\..\\../../etc/passwd.pdf", "u")
    assert ctx.outcome == "READY" and ctx.filename == "passwd.pdf"
    assert ctx.original_filename.endswith("passwd.pdf") and ".." in ctx.original_filename
    ctx.doc.close()
    ctx = intake(VALID_PDF, "cv.pdf\x00.exe", "u")  # NUL-truncation trick -> real extension .exe
    assert ctx.outcome == "REJECTED" and ctx.reason == "unsupported_extension"
    from stages.s1_precheck import sanitize_filename
    assert sanitize_filename("a" * 300 + ".pdf").endswith(".pdf") and len(sanitize_filename("a" * 300 + ".pdf")) == 200
    assert sanitize_filename("CV Jéan Dupont.pdf") == "CV Jéan Dupont.pdf"  # spaces/accents allowed now


def test_utf16_text_is_normalised_to_utf8_for_downstream():
    ctx = intake("Jane Doe\nPython".encode("utf-16"), "cv.txt", "u")
    assert ctx.outcome == "READY" and ctx.text_encoding == "utf-16-le"
    assert ctx.sanitized_artifact.sanitized_bytes.decode("utf-8").startswith("Jane Doe")


def test_filename_sanitised_event_audited(monkeypatch):
    import app.pipeline as pl
    import app.log as log_mod
    events = []
    monkeypatch.setattr(log_mod, "_write_entries", lambda entries: events.extend(entries))
    pl.run_phase1(VALID_PDF, "../../secret/../cv.pdf", "u-aud")
    hits = [e["entry_payload"]["payload"] for e in events
            if e["entry_payload"]["payload"].get("decision") == "FILENAME_SANITISED"]
    assert hits and hits[0]["filename"] == "cv.pdf" and ".." in hits[0]["original_filename"]
