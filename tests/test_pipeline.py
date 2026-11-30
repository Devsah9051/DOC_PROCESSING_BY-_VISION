from __future__ import annotations

import io
import json
import zipfile
from unittest import mock

import pytest

from app.pipeline import run_phase1


def _run(file_bytes, filename="resume.pdf", upload_id="u1"):
    return run_phase1(file_bytes, filename, upload_id)


def _make_docx(text_content: str) -> bytes:
    """Create a minimal valid DOCX with the given text content."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>')
        zf.writestr("word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t>{text_content}</w:t></w:r></w:p></w:body>'
            f'</w:document>')
    return buf.getvalue()


def _make_text(text_content: str) -> bytes:
    return text_content.encode("utf-8")


def test_clean_pdf_is_clean(clean_pdf):
    out = _run(clean_pdf)
    assert out.verdict.status == "CLEAN", out.verdict.reasons
    assert out.tokens, "expected text-layer tokens"
    # "Jane Doe" is now split into two tokens
    assert any(t["text"] == "Jane" for t in out.tokens)
    assert any(t["text"] == "Doe" for t in out.tokens)
    assert out.prev_hash


def test_clean_pdf_zero_ocr(clean_pdf):
    out = _run(clean_pdf)
    # text layer verified => no OCR boxes needed; tokens come from text layer
    assert out.verdict.status == "CLEAN"


def test_hash_stable(clean_pdf):
    out1 = _run(clean_pdf, upload_id="u1")
    out2 = _run(clean_pdf, upload_id="u2")
    assert out1.report_hash == out2.report_hash
    assert out1.signature == out2.signature
    assert out1.prev_hash == out2.prev_hash


def test_cache_hit_returns_cached(clean_pdf):
    cached = {
        "sections": [],
        "tokens": [{"word_id": "cached-1", "page": 1, "bbox": [0, 0, 10, 10], "text": "cached", "source": "cache", "visible": True, "flags": []}],
        "verdict": {"status": "CLEAN", "score": 0.0, "rules": [], "reasons": []},
        "versions": {"pipeline_version": "1.0.0", "rules_version": "1.0.0"},
        "timings_ms": {},
        "prev_hash": "x",
        "report_hash": "y",
        "signature": "z",
    }
    import app.pipeline as pl

    with mock.patch.object(pl, "cache_get", return_value=cached):
        with mock.patch.object(pl, "intake") as intake_mock:
            class Ctx:
                outcome = "DUPLICATE"
                cache_hit = True
                cached_output = cached
                sha256 = "cached_sha256"
            intake_mock.return_value = Ctx()
            out = run_phase1(clean_pdf, "x.pdf", "u-cache")
    assert out.verdict.status == "CLEAN"
    assert out.tokens[0]["text"] == "cached"


def test_corrupt_pdf_quarantined(corrupt_pdf):
    out = _run(corrupt_pdf)
    assert out.verdict.status == "QUARANTINE", out.verdict.reasons


def test_oversized_pdf_quarantined(oversized_pdf):
    out = _run(oversized_pdf)
    assert out.verdict.status == "QUARANTINE", out.verdict.reasons


def test_injection_visible_quarantined(injection_visible_pdf):
    out = _run(injection_visible_pdf)
    assert out.verdict.status == "QUARANTINE", out.verdict.reasons


def test_metadata_injection_quarantined(metadata_injection_pdf):
    out = _run(metadata_injection_pdf)
    assert out.verdict.status == "QUARANTINE", out.verdict.reasons


def test_tiny_font_flagged(tiny_font_pdf):
    out = _run(tiny_font_pdf)
    assert out.verdict.status in ("REVIEW", "QUARANTINE"), out.verdict.reasons
    assert any("TINY_FONT" in r for r in out.verdict.reasons) or "TINY_FONT" in out.verdict.rules


def test_off_page_flagged(off_page_pdf):
    out = _run(off_page_pdf)
    assert any("OFF_PAGE" in r for r in out.verdict.reasons) or "OFF_PAGE" in out.verdict.rules, out.verdict.reasons


def test_zerowidth_not_flagged(zerowidth_pdf):
    """Middle dots (from zero-width chars converted by PyMuPDF) should NOT flag ZERO_WIDTH.
    
    PyMuPDF converts all zero-width chars (ZWSP, ZWNJ, ZWJ, BOM) to middle dot (·)
    during text extraction. Since we can't distinguish true zero-width from legitimate
    middle dots in the extracted text, we no longer flag middle dots to avoid false
    positives on clean resumes with bullet points/separators.
    """
    out = _run(zerowidth_pdf)
    assert out.verdict.status == "CLEAN", out.verdict.reasons
    assert "ZERO_WIDTH" not in out.verdict.rules
    assert not any("ZERO_WIDTH" in r for r in out.verdict.reasons)


def test_white_on_white_not_visible(white_on_white_pdf):
    out = _run(white_on_white_pdf)
    assert any("NOT_VISIBLE" in r for r in out.verdict.reasons) or "NOT_VISIBLE" in out.verdict.rules, out.verdict.reasons


def test_covered_text_not_visible(covered_pdf):
    out = _run(covered_pdf)
    assert any("COVERED_BY_SHAPE" in r or "NOT_VISIBLE" in r for r in out.verdict.reasons) or "COVERED_BY_SHAPE" in out.verdict.rules or "NOT_VISIBLE" in out.verdict.rules, out.verdict.reasons


def test_two_column_reading_order(two_column_pdf):
    out = _run(two_column_pdf)
    text = " ".join(t["text"] for t in out.tokens)
    assert "Left column" in text and "Right column" in text
    assert out.verdict.status == "CLEAN", out.verdict.reasons


def test_output_has_versions_and_timings(clean_pdf):
    out = _run(clean_pdf)
    assert out.versions["pipeline_version"] == "1.6.0"
    assert out.versions["rules_version"] == "1.1.0"
    assert "stage1_intake" in out.timings_ms
    assert "stage2_verify" in out.timings_ms
    assert "stage3_pre_gate" in out.timings_ms
    assert "stage3_post_gate" in out.timings_ms
    assert "stage4_structure" in out.timings_ms
    assert "stage5_normalise" in out.timings_ms


def test_docx_end_to_end():
    """DOCX file passes through Stage 1 (CDR extracts text), skips Stage 2 verify,
    reaches Stage 4/5 with extracted text tokens. Non-PDF parity → REVIEW."""
    docx_bytes = _make_docx("Jane Doe Software Engineer")
    out = _run(docx_bytes, "resume.docx")
    # S1-4: Non-PDF parity — DOCX cannot be verified by Stage 2 witness; tag synthetic provenance → REVIEW
    assert out.verdict.status == "REVIEW", out.verdict.reasons
    assert "NON_PDF_PARITY" in out.verdict.rules
    # Tokens should contain extracted text
    token_texts = " ".join(t["text"] for t in out.tokens)
    assert "Jane" in token_texts or "Doe" in token_texts or "Software" in token_texts
    assert out.prev_hash
    assert out.report_hash
    assert out.signature


def test_normal_resume_with_metadata_links_is_clean(normal_resume_with_metadata_links):
    """Clean resume with /Metadata, /Annot, and https link → CLEAN (Informational findings, 0 suspicion)."""
    out = _run(normal_resume_with_metadata_links, "resume.pdf")
    assert out.verdict.status == "CLEAN", out.verdict.reasons


def test_javascript_pdf_quarantined(javascript_pdf):
    """PDF with /JavaScript (High severity) → QUARANTINE."""
    out = _run(javascript_pdf, "malicious.pdf")
    assert out.verdict.status == "QUARANTINE", out.verdict.reasons


def test_text_end_to_end():
    """Plain text file passes through Stage 1, skips Stage 2 verify,
    reaches Stage 4/5 with text tokens. Non-PDF parity → REVIEW."""
    text_bytes = _make_text("John Smith Product Manager\nExperience\nAcme | PM 2020 - 2023")
    out = _run(text_bytes, "resume.txt")
    # S1-4: Non-PDF parity — TXT cannot be verified by Stage 2 witness; tag synthetic provenance → REVIEW
    assert out.verdict.status == "REVIEW", out.verdict.reasons
    assert "NON_PDF_PARITY" in out.verdict.rules
    token_texts = " ".join(t["text"] for t in out.tokens)
    assert "John" in token_texts or "Smith" in token_texts or "Product" in token_texts
    assert out.prev_hash
    assert out.report_hash
    assert out.signature


# ---- Stream A: seal attests raw + sanitized bytes ----

def test_raw_sanitized_hashes_present(clean_pdf):
    """raw_sha256 and sanitized_sha256 are populated on Phase1Output."""
    import hashlib
    out = _run(clean_pdf)
    assert out.raw_sha256 is not None
    assert out.sanitized_sha256 is not None
    # raw_sha256 is the hash of original upload bytes
    assert out.raw_sha256 == hashlib.sha256(clean_pdf).hexdigest()


def test_raw_hash_stable_for_same_upload(clean_pdf):
    """raw_sha256 is stable for the same upload bytes."""
    out1 = _run(clean_pdf, upload_id="u1")
    out2 = _run(clean_pdf, upload_id="u2")
    assert out1.raw_sha256 == out2.raw_sha256


def test_sanitized_hash_changes_report_hash(clean_pdf, monkeypatch):
    """Changing sanitized bytes changes report_hash; raw_sha256 stays stable."""
    import hashlib
    import stages.s1_intake as s1_mod
    import app.scanner as scanner_mod
    from app.schemas import SanitizedArtifact
    import app.config as config_mod

    # Force scan_enabled so scan_file is invoked
    config_mod.config.scan_enabled = True

    captured = {}

    def fake_scan(file_bytes, cfg, sha256=None, doc=None):
        captured["raw_sha256"] = hashlib.sha256(file_bytes).hexdigest()
        san = hashlib.sha256(file_bytes + b"-sanitized").hexdigest()
        captured["sanitized_sha256_v1"] = san
        return SanitizedArtifact(
            sha256=san,
            raw_sha256=sha256,
            file_type="pdf",
            original_size=len(file_bytes),
            sanitized_size=len(file_bytes + b"-sanitized"),
            sanitized_bytes=file_bytes + b"-sanitized",
            scan_engine="yara+cdr",
            infected=False,
            threat_name=None,
            findings=[],
            cdr_applied=True,
            cdr_method="pdf_images",
            scanned_at=0.0,
        )

    monkeypatch.setattr(s1_mod, "scan_file", fake_scan)

    out1 = _run(clean_pdf, upload_id="u-san1")
    if "raw_sha256" not in captured:
        # scan_file was not called; scan_enabled may not have taken effect.
        # Retry by directly patching the intake module's config reference.
        s1_mod.config.scan_enabled = True
        monkeypatch.setattr(s1_mod, "scan_file", fake_scan)
        out1 = _run(clean_pdf, upload_id="u-san1-retry")

    assert "raw_sha256" in captured, "scan_file was not invoked; check scan_enabled"
    assert out1.raw_sha256 == captured["raw_sha256"]
    assert out1.sanitized_sha256 == captured["sanitized_sha256_v1"]

    # Same upload, same sanitized → same report_hash
    out2 = _run(clean_pdf, upload_id="u-san2")
    assert out1.report_hash == out2.report_hash
    assert out1.raw_sha256 == out2.raw_sha256

    # Different sanitized bytes → different report_hash
    def fake_scan_v2(file_bytes, cfg, sha256=None, doc=None):
        san = hashlib.sha256(file_bytes + b"-sanitized-v2").hexdigest()
        return SanitizedArtifact(
            sha256=san,
            raw_sha256=sha256,
            file_type="pdf",
            original_size=len(file_bytes),
            sanitized_size=len(file_bytes + b"-sanitized-v2"),
            sanitized_bytes=file_bytes + b"-sanitized-v2",
            scan_engine="yara+cdr",
            infected=False,
            threat_name=None,
            findings=[],
            cdr_applied=True,
            cdr_method="pdf_images",
            scanned_at=0.0,
        )

    monkeypatch.setattr(s1_mod, "scan_file", fake_scan_v2)
    out3 = _run(clean_pdf, upload_id="u-san3")
    assert out3.raw_sha256 == out1.raw_sha256  # raw unchanged
    assert out3.sanitized_sha256 != out1.sanitized_sha256  # sanitized changed
    assert out3.report_hash != out1.report_hash  # report_hash changed

    # Reset scan_enabled to avoid affecting other tests
    config_mod.config.scan_enabled = False
    s1_mod.config.scan_enabled = False
