"""Precision / recall per field on the synthetic labelled set (ADR-041 Phase 0.4).

    PYTHONPATH=. python scripts/eval/eval_labelled.py [--json out.json]

Runs the full pipeline on tests/fixtures/eval/*.pdf with the DB stubbed and
compares against the ground-truth JSON next to each PDF. Fields:
  name, email, phone                          (exact, normalised)
  sections        level-1 canonical labels     (set P/R per document, micro-averaged)
  section_bounds  first and last body line of each truth section inside the
                  predicted section with the same label
  subsections     level-2 children (heading text) - requires Phase C
  entry_org / entry_role / entry_start / entry_end   per entry (experience + education)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "tests" / "fixtures" / "eval"


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


class PR:
    def __init__(self):
        self.tp = self.fp = self.fn = 0

    def add(self, tp=0, fp=0, fn=0):
        self.tp += tp
        self.fp += fp
        self.fn += fn

    def result(self):
        p = self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0
        r = self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0
        return {"precision": round(p, 3), "recall": round(r, 3), "tp": self.tp, "fp": self.fp, "fn": self.fn}


def _sections(out):
    """Predicted (label, level, text, children) - works for 1.2/1.3 flat sections
    and 1.4 structured sections (level / parent_id) when present."""
    secs = []
    for s in out.sections:
        d = s.model_dump() if hasattr(s, "model_dump") else dict(s)
        secs.append(d)
    return secs


def evaluate(paths=None) -> dict:
    sys.path.insert(0, str(ROOT))
    from scripts.validate.stub_db import stub_all_db, ensure_seal_key
    ensure_seal_key()
    stub_all_db()
    import app.pipeline as pl
    from stages.s4_structure import SECTION_ALIASES

    m = {k: PR() for k in ("name", "email", "phone", "sections", "section_bounds", "subsections",
                           "entry_org", "entry_role", "entry_start", "entry_end")}
    per_doc = []
    for pdf in sorted(paths or EVAL_DIR.glob("eval_*.pdf")):
        truth = json.loads(pdf.with_suffix(".json").read_text(encoding="utf-8"))
        out = pl.run_phase1(pdf.read_bytes(), "resume.pdf", "eval")
        tree = out.structure_content_tree or {}
        personal = tree.get("personal") or {}
        doc = {"id": truth["id"], "template": truth["template"], "status": out.verdict.status}

        for field in ("name", "email", "phone"):
            pred = personal.get(field)
            ok = pred is not None and _norm(pred) == _norm(truth[field])
            m[field].add(tp=int(ok), fp=int(pred is not None and not ok), fn=int(not ok))
            doc[field] = ok

        secs = _sections(out)
        level1 = [s for s in secs if (s.get("level") in (None, 1)) and s["name"] in SECTION_ALIASES
                  and s["name"] != "contact"]
        pred_labels = {s["name"] for s in level1}
        truth_labels = {t["label"] for t in truth["sections"]}
        m["sections"].add(tp=len(pred_labels & truth_labels), fp=len(pred_labels - truth_labels),
                          fn=len(truth_labels - pred_labels))
        doc["sections_missing"] = sorted(truth_labels - pred_labels)
        doc["sections_extra"] = sorted(pred_labels - truth_labels)

        def _subtree_text(sec) -> str:
            # a level-1 section with sub-sections keeps only its heading in .text;
            # its body lives in the child sections (parent_id chain, Phase C)
            parts, frontier = [sec["text"]], [sec.get("section_id")]
            while frontier:
                pid = frontier.pop()
                if not pid:
                    continue
                for s in secs:
                    if s.get("parent_id") == pid:
                        parts.append(s["text"])
                        frontier.append(s.get("section_id"))
            return "\n".join(parts)

        for t in truth["sections"]:
            cand = [_subtree_text(s) for s in secs if s["name"] == t["label"]]
            ok = any(_norm(t["first_line"]) in _norm(txt) and _norm(t["last_line"]) in _norm(txt)
                     for txt in cand)
            m["section_bounds"].add(tp=int(ok), fn=int(not ok))
            for child in t.get("children", []):
                kids = [s for s in secs if s.get("level") == 2 and _norm(child["heading"]) in _norm(s.get("heading") or s["text"])]
                m["subsections"].add(tp=int(bool(kids)), fn=int(not kids))

        pred_entries = []
        for etype in ("experience", "education"):
            for e in tree.get(etype) or []:
                pred_entries.append((etype, e))
        used = set()
        for t in truth["entries"]:
            match = None
            for k, (etype, e) in enumerate(pred_entries):
                org = e.get("org") or e.get("institution")
                if k not in used and etype == t["section"] and org and _norm(t["org"]) in _norm(org):
                    match = k
                    break
            if match is None:
                for f in ("entry_org", "entry_role", "entry_start", "entry_end"):
                    m[f].add(fn=1)
                continue
            used.add(match)
            e = pred_entries[match][1]
            m["entry_org"].add(tp=1)
            role = e.get("role") or e.get("degree")
            ok = bool(role) and _norm(t["role"]) in _norm(role)
            m["entry_role"].add(tp=int(ok), fp=int(bool(role) and not ok), fn=int(not ok))
            for f, key in (("entry_start", "start"), ("entry_end", "end")):
                if key == "end" and t["is_present"]:
                    ok = bool(e.get("is_present"))
                else:
                    ok = e.get(key) == t[key]
                m[f].add(tp=int(ok), fp=int(e.get(key) is not None and not ok), fn=int(not ok))
        unmatched = len(pred_entries) - len(used)
        m["entry_org"].add(fp=unmatched)
        doc["entries_truth"] = len(truth["entries"])
        doc["entries_matched"] = len(used)
        per_doc.append(doc)

    return {"documents": len(per_doc), "fields": {k: v.result() for k, v in m.items()}, "per_doc": per_doc}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", dest="json_out")
    args = ap.parse_args()
    res = evaluate()
    print(json.dumps({"documents": res["documents"], "fields": res["fields"]}, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
