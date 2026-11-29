"""Per-page full-page OCR timing on corpus CVs (ADR-039 P1-5 before/after).

Usage: PYTHONPATH=. python scripts/validate/ocr_bench.py [pdf ...]
Model load is excluded (warm_up first). Prints JSON; results are not committed.
"""
from __future__ import annotations

import json
import sys
import time

import pymupdf

DEFAULT = [
    "testinggggggg/CV_RosaAdrien.pdf",
    "testinggggggg/CV_Yassine.pdf",
    "testinggggggg/CV_AliliIslem.pdf",
]


def main() -> int:
    from app.config import config
    from stages.s2_verify.ocr import ocr_environment
    from stages.s2_verify.ocr_service import get_ocr_service
    from stages.s2_verify.render_engine import render_page

    config.ocr_timeout = 600  # measure real latency, not the budget
    files = sys.argv[1:] or DEFAULT
    svc = get_ocr_service()
    t0 = time.perf_counter()
    svc.warm_up()
    load_s = round(time.perf_counter() - t0, 2)
    rows = []
    for f in files:
        doc = pymupdf.open(f)
        page = doc[0]
        img = render_page(page, config.dpi)
        region = [(list(page.rect), "full_page_bench")]
        t = time.perf_counter()
        boxes = svc.batch_ocr_page(img, region, 0)
        rows.append({"file": f, "seconds": round(time.perf_counter() - t, 2), "boxes": len(boxes),
                     "sample": " | ".join(b.text for b in boxes[:4])})
        doc.close()
        print(json.dumps(rows[-1]), flush=True)
    out = {"environment": ocr_environment(), "model_load_s": load_s, "pages": rows,
           "mean_s_per_page": round(sum(r["seconds"] for r in rows) / len(rows), 2)}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
