"""ADR-041 Phase 0.4: the synthetic labelled set is deterministic, synthetic and scorable."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

EVAL = Path(__file__).resolve().parent / "fixtures" / "eval"


def test_eval_set_has_20_synthetic_cvs_with_truth():
    pdfs = sorted(EVAL.glob("eval_*.pdf"))
    assert len(pdfs) == 20
    templates = set()
    for p in pdfs:
        t = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
        assert t["name"] and t["sections"] and t["entries"]
        assert t["email"].endswith("@example.org")  # fictional people only
        templates.add(t["template"])
    assert {"single", "sidebar", "two_col", "letter_spaced", "icons", "table", "wrapped",
            "multipage", "subsections"} <= templates
    langs = {json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))["lang"] for p in pdfs}
    assert langs == {"en", "fr"}


def test_generator_is_deterministic(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gen", Path(__file__).resolve().parents[1] / "scripts" / "eval" / "generate_eval_set.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    monkeypatch.setattr(gen, "OUT", tmp_path)
    gen.main()
    for name in ("eval_00.pdf", "eval_07.pdf", "eval_08.json"):
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == \
            hashlib.sha256((EVAL / name).read_bytes()).hexdigest(), name


def test_labelled_scorer_reports_precision_recall():
    from scripts.eval.eval_labelled import evaluate
    res = evaluate(paths=[EVAL / "eval_00.pdf", EVAL / "eval_03.pdf"])
    assert res["documents"] == 2
    for field in ("name", "sections", "section_bounds", "entry_org", "entry_role"):
        assert {"precision", "recall"} <= set(res["fields"][field])
