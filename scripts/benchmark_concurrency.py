"""Benchmark: concurrent request handling."""
from __future__ import annotations

import asyncio
import time

import pymupdf

from stages.s2_verify import verify_pages_async


def make_pdf(pages: int = 2) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Page {i}")
    buf = doc.tobytes()
    doc.close()
    return buf


async def run_one(pdf_bytes: bytes, idx: int):
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    result = await verify_pages_async(doc, f"bench_{idx}", process_pool=None, thread_pool=None)
    doc.close()
    return result


async def benchmark():
    pdf_bytes = make_pdf(2)
    t0 = time.perf_counter()
    await asyncio.gather(*[run_one(pdf_bytes, i) for i in range(5)])
    elapsed = time.perf_counter() - t0
    print(f"5 concurrent: {elapsed:.3f}s (avg {elapsed/5:.3f}s)")
    return elapsed


if __name__ == "__main__":
    asyncio.run(benchmark())