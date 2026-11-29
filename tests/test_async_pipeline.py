from __future__ import annotations

import asyncio

import pymupdf
import pytest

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
    result = asyncio.get_event_loop().run_until_complete(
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
    result = asyncio.get_event_loop().run_until_complete(
        verify_pages_async(doc, "sha_empty", process_pool=None, thread_pool=None)
    )
    assert result[0] == []
    doc.close()


def test_verify_pages_async_multiple_pages():
    doc = pymupdf.open(stream=_make_pdf(3), filetype="pdf")
    result = asyncio.get_event_loop().run_until_complete(
        verify_pages_async(doc, "sha_multi", process_pool=None, thread_pool=None)
    )
    assert len(result[0]) == 3
    doc.close()