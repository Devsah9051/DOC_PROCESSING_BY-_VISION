"""Corpus gate (ADR-041): aggregate quality / speed metrics with the DB stubbed.

    PYTHONPATH=. python scripts/validate/corpus_eval.py [corpus_dir] [--json out.json] [--md out.md --phase NAME]

Never prints or writes document names, emails, phones or any extracted text:
only aggregate counts. The corpus itself is local-only and never committed.

Metrics
  verdicts (per status), rules (per rule id, counted once per document),
  stage 1 outcomes, Stage 2 seconds per page (median / p95, OCR model pre-loaded),
  and on documents with text (>= 1 section):
  name found, email found, phone found, sections per canonical label,
  spurious (non-canonical) sections per doc (median / mean),
  docs with duplicate canonical sections, docs with an experience section,
  docs with experience entries, entries COMPLETE (share).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _pct(n, d):
    return round(100.0 * n / d, 1) if d else 0.0


def evaluate(corpus: Path) -> dict:
    sys.path.insert(0, str(ROOT))
    from scripts.validate.stub_db import stub_all_db, ensure_seal_key
    ensure_seal_key()
    stub_all_db()
    import pymupdf
    import app.pipeline as pl
    from stages.s4_structure import SECTION_ALIASES
    from stages.s2_verify.ocr_service import get_ocr_service
    try:
        get_ocr_service().warm_up()
    except Exception:
        pass

    verdicts, rules, stage1 = Counter(), Counter(), Counter()
    s2_per_page = []
    text_docs = 0
    name = email = phone = 0
    label_counts = Counter()
    spurious = []
    dup_docs = exp_section_docs = exp_entry_docs = 0
    entries_total = entries_complete = 0
    per_doc: dict = {}  # sha256[:12] -> verdict (local JSON only, never in the markdown)
    files = sorted(corpus.glob("*.pdf"))
    for f in files:
        data = f.read_bytes()
        try:
            pages = pymupdf.open(stream=data, filetype="pdf").page_count
        except Exception:
            pages = 1
        out = pl.run_phase1(data, "resume.pdf", "corpus-eval")
        import hashlib as _h
        per_doc[_h.sha256(data).hexdigest()[:12]] = {"status": out.verdict.status,
                                                     "rules": sorted(set(out.verdict.rules)),
                                                     # Stage 3 tier (what unified_scoring changes)
                                                     "tier": getattr(out.file_state, "risk_tier", None)}
        verdicts[out.verdict.status] += 1
        for r in set(out.verdict.rules):
            rules[r] += 1
        if "SCAN_INFECTED" in out.verdict.rules or out.verdict.rules[:1] in (["REJECTED"], ["EXPIRED"]):
            stage1["BLOCKED" if "SCAN_INFECTED" in out.verdict.rules else out.verdict.rules[0]] += 1
        else:
            stage1["READY"] += 1
        if "stage2_verify" in (out.timings_ms or {}) and pages:
            s2_per_page.append(out.timings_ms["stage2_verify"] / 1000.0 / pages)
        if not out.sections:
            continue
        text_docs += 1
        tree = out.structure_content_tree or {}
        p = tree.get("personal") or {}
        name += int(bool(p.get("name")))
        email += int(bool(p.get("email")))
        phone += int(bool(p.get("phone")))
        names = [s.name for s in out.sections if getattr(s, "level", None) in (None, 1)]
        canon = [n for n in names if n in SECTION_ALIASES]
        for n in set(canon):
            label_counts[n] += 1
        spurious.append(sum(1 for n in names if n not in SECTION_ALIASES))
        dup_docs += int(len(canon) != len(set(canon)))
        if "experience" in canon:
            exp_section_docs += 1
            exp = tree.get("experience") or []
            exp_entry_docs += int(bool(exp))
            entries_total += len(exp)
            entries_complete += sum(1 for e in exp if e.get("completeness") == "COMPLETE")

    s2 = sorted(s2_per_page)
    return {
        "files": len(files),
        "verdicts": dict(verdicts),
        "rules_docs": dict(sorted(rules.items(), key=lambda kv: -kv[1])),
        "stage1": dict(stage1),
        "stage2_s_per_page": {
            "median": round(statistics.median(s2), 2) if s2 else None,
            "p95": round(s2[min(len(s2) - 1, int(0.95 * len(s2)))], 2) if s2 else None,
        },
        "text_docs": text_docs,
        "name_found_pct": _pct(name, text_docs),
        "email_found_pct": _pct(email, text_docs),
        "phone_found_pct": _pct(phone, text_docs),
        "sections_per_label": dict(sorted(label_counts.items())),
        "spurious_sections_median": statistics.median(spurious) if spurious else None,
        "spurious_sections_mean": round(statistics.mean(spurious), 2) if spurious else None,
        "dup_canonical_docs_pct": _pct(dup_docs, text_docs),
        "experience_section_docs": exp_section_docs,
        "experience_entries_docs_pct": _pct(exp_entry_docs, exp_section_docs),
        "entries_complete_pct": _pct(entries_complete, entries_total),
        "entries_total": entries_total,
        "per_doc": per_doc,
    }


def to_markdown(res: dict, phase: str, extra: dict | None = None) -> str:
    lines = [f"# Corpus gate — {phase}", "",
             f"Date: {time.strftime('%Y-%m-%d')} · {res['files']} local PDFs (never committed; aggregates only)", ""]
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    for k in ("verdicts", "stage1", "stage2_s_per_page", "text_docs", "name_found_pct", "email_found_pct",
              "phone_found_pct", "spurious_sections_median", "spurious_sections_mean", "dup_canonical_docs_pct",
              "experience_section_docs", "experience_entries_docs_pct", "entries_total", "entries_complete_pct",
              "sections_per_label"):
        lines.append(f"| {k} | {json.dumps(res[k]) if isinstance(res[k], dict) else res[k]} |")
    lines += ["", "Rules (documents in which each rule fired):", "", "| Rule | Docs |", "|---|---|"]
    for r, n in res["rules_docs"].items():
        lines.append(f"| {r} | {n} |")
    if extra:
        lines += ["", "## Labelled synthetic set (tests/fixtures/eval)", "", "| Field | Precision | Recall |", "|---|---|---|"]
        for k, v in extra["fields"].items():
            lines.append(f"| {k} | {v['precision']} | {v['recall']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", nargs="?", default="testinggggggg")
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--md", dest="md_out")
    ap.add_argument("--phase", default="baseline")
    ap.add_argument("--labelled", action="store_true", help="also run the synthetic labelled set")
    args = ap.parse_args()
    res = evaluate(Path(args.corpus))
    extra = None
    if args.labelled:
        from scripts.eval.eval_labelled import evaluate as eval_labelled
        extra = eval_labelled()
        res["labelled"] = extra["fields"]
    print(json.dumps({k: v for k, v in res.items() if k != "per_doc"}, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    if args.md_out:
        Path(args.md_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md_out).write_text(to_markdown(res, args.phase, extra), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
