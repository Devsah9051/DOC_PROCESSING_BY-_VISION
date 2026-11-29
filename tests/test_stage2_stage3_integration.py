from __future__ import annotations

import pymupdf

from app.schemas import Verdict
from stages.s2_verify import verify_pages
from stages.s3_govern import govern_pre, govern_post


def _make_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Hello World")
    buf = doc.tobytes()
    doc.close()
    return buf


def test_verify_then_govern_post_clean():
    doc = pymupdf.open(stream=_make_pdf(), filetype="pdf")
    result = verify_pages(doc, "sha_integ")
    doc.close()
    post = govern_post("u1", "sha_integ", result[5])
    assert post["proceed"] is True
    assert post["file_state"] is not None


def test_govern_post_quarantine():
    v = Verdict(status="QUARANTINE", score=10.0, rules=["INJECTION_STRONG"], reasons=["inj"])
    post = govern_post("u2", "sha_q", v)
    assert post["proceed"] is False


def test_govern_pre_clean():
    class Cfg:
        pipeline_version = "1.0.0"
        rules_version = "1.0.0"
        weights = {}
        scan_enabled = False
        version_service_enabled = False
        version_service_url = ""
        version_service_timeout = 5
        job_service_enabled = False
        job_service_url = ""
        job_service_timeout = 5
        near_dup_service_enabled = False
        near_dup_service_url = ""
        near_dup_service_timeout = 5
        circuit_failure_threshold = 3
        circuit_open_seconds = 60
    assert govern_pre("u3", "sha_pre", Cfg())["proceed"] is True