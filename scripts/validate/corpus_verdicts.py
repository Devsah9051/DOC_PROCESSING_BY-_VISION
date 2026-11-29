"""End-to-end verdicts on corpus CVs with ALL DB writes stubbed (nothing is
written to any database). Usage: PYTHONPATH=. python scripts/validate/corpus_verdicts.py [n]"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from glob import glob


def _stub():
    import app.db as db
    import app.log as log_mod
    import app.pipeline as pl
    import stages.s1_intake as s1
    import stages.s5_normalise as s5
    noop = lambda *a, **k: None  # noqa: E731
    for mod, names in ((db, ["cache_insert", "audit_insert", "scan_result_insert_full", "job_result_insert"]),
                       (s1, ["cache_insert", "scan_result_insert_full"]),
                       (pl, ["cache_insert", "audit_insert", "scan_result_insert_full"]),
                       (s5, ["cache_insert"])):
        for n in names:
            if hasattr(mod, n):
                setattr(mod, n, noop)
    for mod in (db, s1):
        mod.cache_get = lambda *a, **k: None
    s1.get_version = lambda *a, **k: None
    s1.get_version_by_sha256 = lambda *a, **k: None
    s1.register_version = lambda *a, **k: True
    log_mod._write_entries = lambda entries: None


def main() -> int:
    _stub()
    import app.pipeline as pl
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    rows = []
    for f in sorted(glob("testinggggggg/*.pdf"))[:n]:
        t = time.perf_counter()
        out = pl.run_phase1(open(f, "rb").read(), "resume.pdf", "corpus-verdicts")
        tree = out.structure_content_tree or {}
        rows.append({
            "file": f.split("\\")[-1].split("/")[-1], "status": out.verdict.status,
            "rules": out.verdict.rules[:6], "s": round(time.perf_counter() - t, 1),
            "ocr_ms": out.timings_ms.get("stage2_verify"),
            "experience": len(tree.get("experience") or []), "skills": len(out.normalised_tokens),
        })
        print(json.dumps(rows[-1]), flush=True)
    print(json.dumps({"verdicts": dict(Counter(r["status"] for r in rows))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
