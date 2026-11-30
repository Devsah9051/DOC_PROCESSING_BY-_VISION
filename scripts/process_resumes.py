"""Process every resume in testinggggggg.zip through Stage 2 (verify) + Stage 3 (govern).

- Stubs the DB layer so no Postgres is required (mirrors tests/conftest.py).
- Opens PDFs and images directly with PyMuPDF (images become scanned 1-page docs).
- Captures per-file results, exceptions and tracebacks; writes JSON + prints a report.

Usage: python scripts/process_resumes.py [--limit N] [--no-ocr]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ZIP = ROOT / "testinggggggg.zip"
OUT_DIR = ROOT / "testinggggggg"
RESULTS = ROOT / "testinggggggg_results.json"


def stub_db() -> None:
    import app.db as db
    import stages.s3_govern as s3

    db.cache_get = lambda *a, **k: None
    db.cache_insert = lambda *a, **k: None
    db.audit_insert = lambda *a, **k: None
    db.pool = lambda: None
    s3.append_log = lambda *a, **k: None


def extract() -> list[Path]:
    OUT_DIR.mkdir(exist_ok=True)
    with zipfile.ZipFile(ZIP) as z:
        z.extractall(OUT_DIR)
    files = sorted(p for p in OUT_DIR.rglob("*") if p.suffix.lower() in (".pdf", ".jpg", ".jpeg", ".png"))
    return files


def process_one(path: Path, use_ocr: bool) -> dict:
    import pymupdf
    from stages.s2_verify import verify_pages
    from stages.s3_govern import govern_pre, govern_post
    from app.config import config

    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    rec = {
        "file": path.name,
        "ext": path.suffix.lower(),
        "size": len(raw),
        "sha256": sha[:16],
        "ok": False,
        "error": None,
        "traceback": None,
    }
    t0 = time.time()
    doc = None
    try:
        doc = pymupdf.open(stream=raw, filetype=path.suffix.lower().lstrip("."))
        rec["pages"] = doc.page_count

        # ---- Stage 2 ----
        s2 = verify_pages(doc, sha)
        (page_reports, flags, matched, ocr_only, clean_text, verdict,
         block_records, parse_status, clean_sha) = s2
        rec["stage2"] = {
            "verdict": verdict.status,
            "score": round(verdict.score, 2),
            "rules": verdict.rules,
            "parse_status": parse_status,
            "flags": sorted({f[0] for f in flags}),
            "n_flags": len(flags),
            "n_matched": len(matched),
            "n_ocr_only": len(ocr_only),
            "ocr_used_pages": sum(1 for pr in page_reports if pr.ocr_used),
            "needs_ocr_pages": sum(1 for pr in page_reports if pr.needs_ocr),
            "clean_text_len": len(clean_text),
        }

        # ---- Stage 3 ----
        pre = govern_pre(f"upload_{sha[:12]}", sha, config)
        post = govern_post(f"upload_{sha[:12]}", sha, verdict)
        fs = post.get("file_state")
        rec["stage3"] = {
            "pre_proceed": pre.get("proceed"),
            "pre_reason": pre.get("reason"),
            "post_proceed": post.get("proceed"),
            "post_reason": post.get("reason"),
            "tier": getattr(fs, "risk_tier", None),
            "parse_status": getattr(fs, "parse_status", None),
            "n_findings": len(getattr(fs, "findings", []) or []),
        }
        rec["ok"] = True
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["traceback"] = traceback.format_exc()
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
        rec["elapsed_s"] = round(time.time() - t0, 2)
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-ocr", action="store_true")
    args = ap.parse_args()

    stub_db()
    if args.no_ocr:
        # Force OCR unavailable via the breaker path (offline-friendly).
        from app.config import config
        config.ocr_batch_enabled = False

    files = extract()
    if args.limit:
        files = files[: args.limit]
    print(f"[info] {len(files)} files; ocr={'off' if args.no_ocr else 'on'}", flush=True)

    results = []
    for i, p in enumerate(files, 1):
        r = process_one(p, use_ocr=not args.no_ocr)
        results.append(r)
        tag = "OK " if r["ok"] else "ERR"
        s2 = r.get("stage2", {})
        print(
            f"[{i:3}/{len(files)}] {tag} {p.name:<34} "
            f"{s2.get('verdict','-'):<10} {s2.get('parse_status','-'):<20} "
            f"{r['elapsed_s']}s {r['error'] or ''}",
            flush=True,
        )

    RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")
    ok = sum(1 for r in results if r["ok"])
    print(f"\n[done] {ok}/{len(results)} ok -> {RESULTS}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())