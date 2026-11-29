"""Benchmark: 10-page PDF latency."""
from __future__ import annotations

import time

import pymupdf

from stages.s2_verify import verify_pages


def make_pdf(pages: int = 10) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Hello World Page {i}")
    buf = doc.tobytes()
    doc.close()
    return buf


def benchmark():
    doc = pymupdf.open(stream=make_pdf(10), filetype="pdf")
    t0 = time.perf_counter()
    result = verify_pages(doc, "bench_sha")
    elapsed = time.perf_counter() - t0
    doc.close()
    print(f"10-page PDF: {elapsed:.3f}s (pages={len(result[0])}, flags={len(result[1])}, verdict={result[5].status})")
    return elapsed


if __name__ == "__main__":
    benchmark()