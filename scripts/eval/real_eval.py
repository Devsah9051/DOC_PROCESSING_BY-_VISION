"""Score the pipeline against hand-made labels for REAL resumes (ADR-047).

    PYTHONPATH=. python scripts/eval/real_eval.py [--dir 43_Test_Resumes] [--labels .r43_labels] [--json out.json]

Labels (one JSON per PDF, git-ignored, never committed): name, email, phone,
sections [{heading, label}], experience [{title, org, start, end}],
education [{institution, degree, year}], skills [..].

Only AGGREGATES are printed (the resumes are personal data). ``--json`` writes
per-document scores keyed by file name, without any extracted text.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANON = {"contact", "summary", "experience", "education", "skills", "certifications", "projects", "publications",
         "awards", "languages", "interests", "volunteering", "references"}


def _n(s) -> str:
    return re.sub(r"[^a-z0-9@.+]+", " ", str(s or "").lower()).strip()


def _alnum(s) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def _digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def _close(a, b, thr=85) -> bool:
    from rapidfuzz import fuzz
    a, b = _n(a), _n(b)
    if not a or not b:
        return False
    return a == b or a in b or b in a or fuzz.ratio(a, b) >= thr or fuzz.token_set_ratio(a, b) >= 90


def _install_s2_cache(cache_dir: Path) -> None:
    """Cache Stage 2 (OCR) results per document sha so Stage 4/5 changes can be
    re-scored without re-running OCR. Development aid only; the cache holds the
    pipeline's own intermediate output and lives in a local, git-ignored dir."""
    import hashlib
    import pickle
    import app.pipeline as pl
    cache_dir.mkdir(parents=True, exist_ok=True)
    real = pl.verify_pages

    def cached(doc, sha256, cfg):
        key = hashlib.sha256((sha256 + str(getattr(cfg, "pipeline_version", ""))).encode()).hexdigest()[:32]
        f = cache_dir / f"{key}.pkl"
        if f.exists():
            res = pickle.loads(f.read_bytes())
            try:  # re-apply the current size / bold decision to cached OCR lines
                from stages.s2_verify.ocr_typography import decide
                decide(res[3])
            except Exception:
                pass
            return res
        res = real(doc, sha256, cfg)
        f.write_bytes(pickle.dumps(res))
        return res

    pl.verify_pages = cached


def evaluate(pdf_dir: Path, labels: Path, s2_cache: Path | None = None) -> dict:
    sys.path.insert(0, str(ROOT))
    from scripts.validate.stub_db import ensure_seal_key, stub_all_db
    ensure_seal_key()
    stub_all_db()
    import pymupdf
    import app.pipeline as pl
    if s2_cache:
        _install_s2_cache(s2_cache)
    from stages.s2_verify.ocr_service import get_ocr_service
    try:
        get_ocr_service().warm_up()
    except Exception:
        pass

    hit, tot = Counter(), Counter()
    status = Counter()
    s2 = []
    per_doc = {}
    for lab_path in sorted(labels.glob("*.json")):
        lab = json.loads(lab_path.read_text(encoding="utf-8"))
        pdf = pdf_dir / lab["file"]
        if not pdf.exists():
            continue
        raw = pdf.read_bytes()
        t0 = time.perf_counter()
        try:
            out = pl.run_phase1(raw, "resume.pdf", "real-eval")
        except Exception as e:  # a crash is a finding
            status["ERROR"] += 1
            per_doc[lab["file"]] = {"error": type(e).__name__}
            continue
        wall = time.perf_counter() - t0
        tier = out.file_state.risk_tier if out.file_state else out.verdict.status
        status[tier] += 1
        npages = pymupdf.open(stream=raw, filetype="pdf").page_count
        s2.append((out.timings_ms or {}).get("stage2_verify", 0) / 1000 / max(1, npages))
        tree = out.structure_content_tree or {}
        pers = tree.get("personal") or {}
        d = {"tier": tier, "wall_s": round(wall, 1)}

        # contact fields (only when the label has them)
        if lab.get("name"):
            tot["name"] += 1
            ok = _close(pers.get("name"), lab["name"], 90)
            hit["name"] += ok
            d["name"] = ok
        if lab.get("email"):
            tot["email"] += 1
            ok = _alnum(pers.get("email")) == _alnum(lab["email"])
            hit["email"] += ok
            d["email"] = ok
        if lab.get("phone"):
            tot["phone"] += 1
            p, t = _digits(pers.get("phone")), _digits(lab["phone"])
            ok = bool(p) and (p[-8:] == t[-8:])
            hit["phone"] += ok
            d["phone"] = ok

        # sections: canonical labels (set P/R per document)
        truth = {s["label"] for s in lab.get("sections", []) if s.get("label") in CANON and s["label"] != "contact"}
        pred = {s.name for s in out.sections if getattr(s, "level", 1) in (None, 1) and s.name in CANON
                and s.name != "contact"}
        hit["sec_tp"] += len(truth & pred)
        tot["sec_fp"] += len(pred - truth)
        tot["sec_fn"] += len(truth - pred)
        d["sections_missing"] = sorted(truth - pred)
        d["sections_extra"] = sorted(pred - truth)

        # experience entries
        exp = list(tree.get("experience") or [])
        used = set()
        for e in lab.get("experience", []):
            tot["job"] += 1
            k = next((i for i, p in enumerate(exp) if i not in used and (
                _close(e.get("org"), p.get("org")) or _close(e.get("org"), p.get("role"))
                or _close(e.get("title"), p.get("role")) or _close(e.get("title"), p.get("org")))), None)
            if k is None:
                continue
            used.add(k)
            p = exp[k]
            hit["job_found"] += 1
            org_ok = _close(e.get("org"), p.get("org")) if e.get("org") else True
            role_ok = _close(e.get("title"), p.get("role")) if e.get("title") else True
            date_ok = bool(p.get("start")) if e.get("start") else True
            hit["job_org"] += org_ok
            hit["job_role"] += role_ok
            hit["job_dates"] += date_ok
            hit["job_complete"] += org_ok and role_ok and date_ok
        tot["job_pred"] += len(exp)
        hit["job_pred_matched"] += len(used)

        edu = list(tree.get("education") or [])
        for e in lab.get("education", []):
            tot["edu"] += 1
            hit["edu_inst"] += any(_close(e.get("institution"), p.get("institution")) or
                                   _close(e.get("institution"), p.get("degree")) for p in edu)

        toks = out.normalised_tokens or []
        got = " | ".join(_n(t.get("skill")) for t in toks)
        d["skills_found"] = 0
        d["skills_total"] = len(lab.get("skills", []))
        for s in lab.get("skills", []):
            tot["skill"] += 1
            # a label may hold a whole category line ("Languages: Java, C#, Python"):
            # it counts when most of its items are found
            body = s.split(":", 1)[1] if ":" in s[:40] else s
            parts = [x for x in (_n(p) for p in re.split(r"[,;|/]", body)) if x]
            if len(parts) > 1:
                ok = sum(p in got for p in parts) >= 0.6 * len(parts)
            else:
                ok = bool(_n(s)) and _n(s) in got
            hit["skill"] += ok
            d["skills_found"] += ok
        per_doc[lab["file"]] = d

    def pct(a, b):
        return round(100.0 * hit[a] / tot[b], 1) if tot[b] else None

    sec_p = hit["sec_tp"] / (hit["sec_tp"] + tot["sec_fp"]) if hit["sec_tp"] + tot["sec_fp"] else 0
    sec_r = hit["sec_tp"] / (hit["sec_tp"] + tot["sec_fn"]) if hit["sec_tp"] + tot["sec_fn"] else 0
    return {
        "documents": sum(status.values()),
        "risk_tiers": dict(status),
        "name": pct("name", "name"), "email": pct("email", "email"), "phone": pct("phone", "phone"),
        "section_precision": round(100 * sec_p, 1), "section_recall": round(100 * sec_r, 1),
        "jobs_found": pct("job_found", "job"), "job_org": pct("job_org", "job"), "job_title": pct("job_role", "job"),
        "job_dates": pct("job_dates", "job"), "jobs_complete": pct("job_complete", "job"),
        "spurious_jobs_pct": round(100 * (tot["job_pred"] - hit["job_pred_matched"]) / tot["job_pred"], 1)
        if tot["job_pred"] else None,
        "edu_institution": pct("edu_inst", "edu"),
        "skill_recall": pct("skill", "skill"),
        "stage2_s_per_page": {"median": round(statistics.median(s2), 2) if s2 else None,
                              "p95": round(sorted(s2)[int(0.95 * (len(s2) - 1))], 2) if s2 else None},
        "counts": {k: tot[k] for k in ("name", "email", "phone", "job", "edu", "skill")},
        "per_doc": per_doc,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "43_Test_Resumes"))
    ap.add_argument("--labels", default=str(ROOT / ".r43_labels"))
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--s2-cache", help="dev: cache Stage 2 results in this (git-ignored) directory")
    a = ap.parse_args()
    res = evaluate(Path(a.dir), Path(a.labels), Path(a.s2_cache) if a.s2_cache else None)
    print(json.dumps({k: v for k, v in res.items() if k != "per_doc"}, indent=1))
    if a.json_out:
        Path(a.json_out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
