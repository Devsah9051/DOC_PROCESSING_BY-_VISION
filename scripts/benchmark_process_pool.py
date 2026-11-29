"""ADR-039 P2-9: does a ProcessPoolExecutor speed up Stage 2 ghost-diff +
contrast (_cpu_page_work) versus running it inline?

Usage: PYTHONPATH=. python scripts/benchmark_process_pool.py [pdf ...]
Only numpy arrays cross the process boundary (no pymupdf objects).
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from glob import glob

import pymupdf


def _page_inputs(path: str, cfg):
    from stages.s2_verify.text_extractor import _extract_text_words
    from stages.s2_verify.render_engine import render_page, make_text_erased
    doc = pymupdf.open(path)
    out = []
    for page in doc:
        words = _extract_text_words(page, page.number, doc)
        words = [{"bbox": w["bbox"], "color": w.get("color", 0)} for w in words]
        orig = render_page(page, cfg.dpi)
        erased = make_text_erased(doc, page.number, cfg.dpi).image
        out.append((page.number, words, orig, erased))
    doc.close()
    return out


def main() -> int:
    from app.config import config
    from stages.s2_verify import _cpu_page_work

    files = sys.argv[1:] or sorted(glob("testinggggggg/*.pdf"))[:12]
    pages = [p for f in files for p in _page_inputs(f, config)]
    n_words = sum(len(p[1]) for p in pages)

    t = time.perf_counter()
    for pno, words, orig, erased in pages:
        _cpu_page_work(pno, words, orig, erased, config)
    inline_s = time.perf_counter() - t

    results = {"pages": len(pages), "words": n_words, "inline_s": round(inline_s, 3)}
    for workers in (2, 4):
        with ProcessPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_cpu_page_work, [pages[0][0]], [pages[0][1]], [pages[0][2]], [pages[0][3]], [config]))  # warm
            t = time.perf_counter()
            list(pool.map(_cpu_page_work, *zip(*[(p[0], p[1], p[2], p[3], config) for p in pages])))
            results[f"pool{workers}_s"] = round(time.perf_counter() - t, 3)
    results["inline_ms_per_page"] = round(1000 * inline_s / max(1, len(pages)), 1)
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
