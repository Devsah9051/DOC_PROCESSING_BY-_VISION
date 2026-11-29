from __future__ import annotations

import asyncio

import pymupdf
import pytest

from app.config import config
from stages.s2_verify import verify_pages, verify_pages_async

pytestmark = pytest.mark.no_stress


def _make_pdf(pages: int = 2) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Hello page {i}")
    buf = doc.tobytes()
    doc.close()
    return buf


def test_verify_pages_async_returns_9_tuple():
    doc = pymupdf.open(stream=_make_pdf(2), filetype="pdf")
    result = asyncio.run(
        verify_pages_async(doc, "sha_test", process_pool=None, thread_pool=None)
    )
    assert len(result) == 9
    doc.close()


def test_verify_pages_sync_still_works():
    doc = pymupdf.open(stream=_make_pdf(1), filetype="pdf")
    assert len(verify_pages(doc, "sha_sync")) == 9
    doc.close()


def test_verify_pages_async_empty_doc():
    doc = pymupdf.open()
    result = asyncio.run(
        verify_pages_async(doc, "sha_empty", process_pool=None, thread_pool=None)
    )
    assert result[0] == []
    doc.close()


def test_verify_pages_async_multiple_pages():
    doc = pymupdf.open(stream=_make_pdf(3), filetype="pdf")
    result = asyncio.run(
        verify_pages_async(doc, "sha_multi", process_pool=None, thread_pool=None)
    )
    assert len(result[0]) == 3
    doc.close()


# --- Fix 1: Async pre-gate runs before Stage 2 verify ---

def test_async_pre_gate_before_verify():
    """govern_pre must be called BEFORE verify_pages_async in the async pipeline path."""
    import app.pipeline as pl
    import stages.s1_intake as s1_mod
    from app.schemas import Phase1Output, Verdict, SanitizedArtifact
    from stages.s1_intake import IntakeContext
    from unittest import mock

    govern_pre_called = []

    # Mock intake to return READY with a PDF doc (bypasses no_stress DB stubbing)
    def fake_intake(file_bytes, filename, upload_id, cfg=config, job=None):
        import pymupdf
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Hello page 0")
        buf = doc.tobytes()
        doc.close()
        san = SanitizedArtifact(
            sha256="x", raw_sha256="x", file_type="pdf",
            original_size=len(file_bytes), sanitized_size=len(buf),
            sanitized_bytes=buf, scan_engine="passthrough",
            infected=False, threat_name=None, findings=[], cdr_applied=False,
            cdr_method=None, scanned_at=0.0,
        )
        return IntakeContext(
            outcome="READY", sha256="x", size_bytes=len(file_bytes), filename=filename,
            file_type="pdf", track="resume", version_id="", version_seq=0,
            uploaded_at=0.0, reason="", doc=pymupdf.open(stream=buf, filetype="pdf"),
            sanitized_artifact=san, scan_findings=[],
        )

    def fake_govern_pre(upload_id, sha256, cfg, scan_findings=None, version_seq=0, **kwargs):
        govern_pre_called.append(True)
        return {"proceed": True, "reason": "ok"}

    async def fake_verify_pages_async(doc, sha256, config, process_pool=None, thread_pool=None):
        # Verify govern_pre was called before this function
        assert govern_pre_called, "govern_pre must be called before verify_pages_async"
        return ([], [], [], "", "CLEAN", type("V", (), {"status": "CLEAN", "score": 0.0, "rules": [], "reasons": []})(), [], "PARSED", "")

    def fake_govern_post(upload_id, sha256, verdict, quarantine_payload=None, scan_findings=None, cdr_applied=False, **kwargs):
        return {"proceed": True, "reason": "ok", "file_state": None}

    def fake_extract_structure(clean_text, word_records, track, uploaded_at, **kwargs):
        return type("SR", (), {"sections": [], "fields": [], "date_intervals": [], "labels": [], "rule_flags": [], "manipulation_flags": [], "conservation_ledger": [], "record_root": "root", "pii_ref": "pii", "track": "resume"})()

    def fake_build_output(**kwargs):
        return Phase1Output(sections=[], tokens=[], verdict=Verdict(status="CLEAN", score=0.0, rules=[], reasons=[]), versions={"pipeline_version": "1.0.0", "rules_version": "1.0.0"}, timings_ms={}, prev_hash="sha", report_hash="hash", signature="sig")

    def fake_write_cache(sha256, output):
        pass

    def fake_cache_get(sha256, pipeline_version, rules_version, parser_build_id=""):
        return None

    def fake_audit_insert(upload_id, sha256, status, rules, quarantine_payload=None):
        pass

    def fake_append_log(kind, payload):
        pass

    with mock.patch.object(pl, "intake", side_effect=fake_intake), \
         mock.patch.object(pl, "govern_pre", side_effect=fake_govern_pre), \
         mock.patch.object(pl, "verify_pages_async", side_effect=fake_verify_pages_async), \
         mock.patch.object(pl, "govern_post", side_effect=fake_govern_post), \
         mock.patch.object(pl, "extract_structure", side_effect=fake_extract_structure), \
         mock.patch.object(pl, "build_output", side_effect=fake_build_output), \
         mock.patch.object(pl, "write_cache", side_effect=fake_write_cache), \
         mock.patch.object(pl, "cache_get", side_effect=fake_cache_get), \
         mock.patch.object(s1_mod, "cache_get", side_effect=fake_cache_get), \
         mock.patch.object(pl, "audit_insert", side_effect=fake_audit_insert), \
         mock.patch.object(pl, "append_log", side_effect=fake_append_log):
        out = pl.run_phase1(b"%PDF-1.4 fake", "test.pdf", "u_async_order")
        assert govern_pre_called, "govern_pre must be called in async path"
        assert out.verdict.status == "CLEAN"