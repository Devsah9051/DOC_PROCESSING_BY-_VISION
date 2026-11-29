"""Corpus false-positive measurement (ADR-039).

Usage:
    PYTHONPATH=. python scripts/validate/corpus_measure.py [corpus_dir] [--json out.json] [--stage2]

Measures, per PDF in the corpus directory:
  * Stage 1 outcome (intake with DB calls stubbed - nothing is written)
  * every High YARA / raw-scan finding
  * Stage 2 cheap-rule hits: MIXED_SCRIPT, COVERED_BY_SHAPE (High/Medium vs Informational)
  * Stage 2 per-page time and the number of page.get_drawings() calls

Results are printed (and optionally written as JSON). They are never committed:
the corpus is local-only test data.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path


def _stub_db():
    import stages.s1_intake as s1

    s1.cache_get = lambda *a, **k: None
    s1.get_version = lambda *a, **k: None
    s1.get_version_by_sha256 = lambda *a, **k: None
    s1.register_version = lambda *a, **k: True
    s1.cache_insert = lambda *a, **k: None
    s1.scan_result_insert_full = lambda *a, **k: None
    return s1


def _stage2_rules(pdf_bytes: bytes, cfg) -> dict:
    """Run the Stage 2 per-page rule pass (no OCR) and count rule hits."""
    import pymupdf
    from stages.s2_verify import _process_page

    calls = {"n": 0}
    orig_get = pymupdf.Page.get_drawings

    def counting(self, *a, **k):
        calls["n"] += 1
        return orig_get(self, *a, **k)

    pymupdf.Page.get_drawings = counting
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        flags, text_words, inj, page_images, reports = [], [], [], {}, []
        t0 = time.perf_counter()
        for page in doc:
            _process_page(page, doc, cfg, flags, text_words, inj, page_images, reports)
        elapsed = time.perf_counter() - t0
        pages = len(doc)
        doc.close()
    finally:
        pymupdf.Page.get_drawings = orig_get
    by_rule = Counter(f[0] for f in flags)
    sev = {}
    for f in flags:
        sev.setdefault(f[0], set()).add(str(f[2]).lower())
    return {
        "pages": pages,
        "seconds": round(elapsed, 3),
        "seconds_per_page": round(elapsed / pages, 3) if pages else 0.0,
        "get_drawings_calls": calls["n"],
        "rule_counts": dict(by_rule),
        "rule_severities": {k: sorted(v) for k, v in sev.items()},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", nargs="?", default="testinggggggg")
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--stage2", action="store_true", help="also run the Stage 2 rule pass")
    args = ap.parse_args()

    from app.config import config
    from app.scanner import yara_scan

    s1 = _stub_db()
    files = sorted(Path(args.corpus).glob("*.pdf"))
    rows = []
    for p in files:
        data = p.read_bytes()
        row = {"file": p.name}
        ctx = s1.intake(data, p.name, "corpus-measure", config)
        row["stage1_outcome"] = ctx.outcome
        row["stage1_reason"] = ctx.reason
        row["stage1_high"] = sorted({f.rule_id for f in (ctx.scan_findings or []) if f.severity == "High"})
        row["yara_high"] = sorted({f.rule_id for f in yara_scan(data) if f.severity == "High"})
        try:
            if ctx.doc is not None:
                ctx.doc.close()
        except Exception:
            pass
        if args.stage2:
            try:
                row["stage2"] = _stage2_rules(data, config)
            except Exception as exc:  # measurement must not stop on one file
                row["stage2"] = {"error": str(exc)}
        rows.append(row)
        print(f"{p.name}: {row['stage1_outcome']} {row['stage1_reason'] or ''} {row['stage1_high']}", flush=True)

    n = len(rows)
    blocked = [r for r in rows if r["stage1_outcome"] == "BLOCKED"]
    yara_counter = Counter(rid for r in rows for rid in r["yara_high"])
    summary = {
        "files": n,
        "stage1_blocked": len(blocked),
        "stage1_blocked_files": [r["file"] for r in blocked],
        "stage1_block_reasons": dict(Counter(r["stage1_reason"] for r in blocked)),
        "yara_high_by_rule": dict(yara_counter),
    }
    if args.stage2:
        s2 = [r["stage2"] for r in rows if "rule_counts" in r.get("stage2", {})]
        summary["mixed_script_files"] = sum(1 for s in s2 if s["rule_counts"].get("MIXED_SCRIPT"))
        summary["covered_by_shape_files"] = sum(1 for s in s2 if s["rule_counts"].get("COVERED_BY_SHAPE"))
        summary["covered_by_shape_info_files"] = sum(1 for s in s2 if s["rule_counts"].get("COVERED_BY_SHAPE_INFO"))
        pages = sum(s["pages"] for s in s2) or 1
        summary["stage2_seconds_per_page"] = round(sum(s["seconds"] for s in s2) / pages, 3)
        summary["get_drawings_calls_per_page"] = round(sum(s["get_drawings_calls"] for s in s2) / pages, 2)
    print(json.dumps(summary, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
