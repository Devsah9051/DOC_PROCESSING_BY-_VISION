"""ADR-039 remaining items: real SSE stage progress (P2-15), whitespace-gutter
column detection (P3-21), OCR environment pairing (P1-5)."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pymupdf
import pytest

from app.config import config


# ---------------- P2-15 real per-stage progress ----------------

ENGINE_ORDER = ["stage1_intake", "stage3_pre_gate", "stage2_verify", "stage3_post_gate",
                "stage4_structure", "stage5_normalise"]


def test_engine_progress_in_stage_order_with_real_timings(clean_pdf):
    import app.pipeline as pl
    events = []
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-prog", progress=lambda s, st, ms=None: events.append((s, st, ms)))
    done = [(s, ms) for s, st, ms in events if st == "done"]
    assert [s for s, _ in done] == ENGINE_ORDER
    running = [s for s, st, _ in events if st == "running"]
    assert running == ENGINE_ORDER
    for s, ms in done:
        assert ms == out.timings_ms[s]  # the engine's own measured duration
    assert len({ms for _, ms in done}) > 1  # not one copied total


def test_async_driver_reports_progress(clean_pdf):
    import app.pipeline as pl
    events = []
    asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u-prog-a",
                                    progress=lambda s, st, ms=None: events.append((s, st))))
    assert [s for s, st in events if st == "done"] == ENGINE_ORDER


def test_progress_callback_errors_never_break_pipeline(clean_pdf):
    import app.pipeline as pl

    def boom(*a, **k):
        raise RuntimeError("ui gone")
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-prog-x", progress=boom)
    assert out.verdict.status in ("CLEAN", "REVIEW")


def test_sse_events_in_stage_order_with_distinct_timings(clean_pdf, monkeypatch):
    import app.jobs as jobs
    from app import db
    monkeypatch.setattr(db, "job_result_insert", lambda *a: None)

    async def scenario():
        jm = jobs.JobManager()
        job = jm.create_job("r.pdf", "application/pdf", len(clean_pdf), clean_pdf)
        await jm.run_pipeline(job, clean_pdf, "r.pdf", "u-sse")
        evs = []
        while not job.queue.empty():
            evs.append(job.queue.get_nowait())
        return job, evs
    job, evs = asyncio.run(scenario())
    assert job.status == "complete"
    live_done = []
    seen_stage = []
    for e in evs:
        if e.status in ("running", "done") and e.output is None and e.task == jobs.STAGE_SUBTASKS[e.stage][0] or (
                e.stage == "govern" and e.task in ("pre_gate", "suspicion") and e.output is None and e.status in ("running", "done")):
            if e.status == "done":
                live_done.append((e.stage, e.task, e.ms))
            if not seen_stage or seen_stage[-1] != (e.stage, e.task):
                seen_stage.append((e.stage, e.task))
    order = [(s, t) for s, t, _ in live_done]
    assert order == [("intake", "file_type"), ("govern", "pre_gate"), ("verify", "text_extract"),
                     ("govern", "suspicion"), ("structure", "sections"), ("normalise", "canonicalise")]
    assert len({ms for _, _, ms in live_done}) > 1
    # final events carry the outputs, with each stage's real (not total) time
    final = {(e.stage, e.task): e for e in evs if e.status == "done" and e.output is not None}
    assert final[("normalise", "canonicalise")].output.get("normalised_tokens") is not None
    timings = job.result["timings_ms"]
    assert final[("structure", "sections")].ms == timings["stage4_structure"]


# ---------------- P3-21 gutter-based columns ----------------

def _two_column_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 50), "Jane Doe Senior Engineer", fontsize=16)
    left = ["SKILLS", "Python", "Java", "SQL", "LANGUAGES", "English", "French", "Spanish"]
    right = ["EXPERIENCE", "Acme Corp | Engineer 2020 - 2023", "- Built data pipelines",
             "- Led migration to cloud", "Beta Inc | Developer 2017 - 2020", "- Wrote APIs",
             "EDUCATION", "MIT | BSc Computer Science 2013 - 2017"]
    y = 100
    for i in range(max(len(left), len(right))):
        if i < len(left):
            page.insert_text((40, y), left[i], fontsize=10)
        if i < len(right):
            page.insert_text((230, y + 3), right[i], fontsize=10)  # baselines offset by 3pt
        y += 30
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def _words(pdf: bytes):
    from stages.s2_verify.verdict_engine import MatchedWord
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    out = []
    for p in doc:
        for i, w in enumerate(p.get_text("words")):
            out.append(MatchedWord(f"w{p.number}-{i}", p.number, tuple(w[:4]), w[4], "text_layer",
                                   True, [], "CORROBORATED"))
    doc.close()
    return out


def test_gutter_breaks_found_per_page():
    from stages.layout_gutters import gutter_breaks
    breaks = gutter_breaks(_words(_two_column_pdf()))
    assert len(breaks) == 1 and 100 < breaks[0] < 230


def test_right_aligned_dates_are_not_a_column():
    from stages.layout_gutters import gutter_breaks
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    y = 80
    for i in range(10):
        page.insert_text((40, y), f"Company {i} Senior Software Engineer working on systems", fontsize=10)
        page.insert_text((520, y), "2020", fontsize=10)
        y += 20
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    assert gutter_breaks(_words(buf.getvalue())) == []


def test_gutter_reading_order_reads_each_column_top_to_bottom(monkeypatch):
    from stages.s2_verify.verdict_engine import _reading_order_text
    monkeypatch.setattr(config, "column_gutter_detection", True)
    text = _reading_order_text(_words(_two_column_pdf()))
    lines = text.splitlines()
    assert lines[0].startswith("Jane Doe")
    i_skills, i_spanish = lines.index("SKILLS"), lines.index("Spanish")
    i_exp = lines.index("EXPERIENCE")
    assert i_skills < i_spanish < i_exp  # whole left column before right column
    assert lines.index("Acme Corp | Engineer 2020 - 2023") < lines.index("- Wrote APIs") < lines.index("EDUCATION")


def test_gutter_flag_off_keeps_previous_behaviour(monkeypatch):
    from stages.s2_verify.verdict_engine import _reading_order_text
    words = _words(_two_column_pdf())
    monkeypatch.setattr(config, "column_gutter_detection", False)
    before = _reading_order_text(words)
    monkeypatch.setattr(config, "column_gutter_detection", True)
    after = _reading_order_text(words)
    monkeypatch.setattr(config, "column_gutter_detection", False)
    assert _reading_order_text(words) == before
    assert config.column_gutter_detection is False or after


def test_gutter_experience_section_contains_its_own_entries(monkeypatch):
    import app.pipeline as pl
    monkeypatch.setattr(config, "column_gutter_detection", True)
    out = pl.run_phase1(_two_column_pdf(), "resume.pdf", "u-gutter")
    sec = {s.name: s.text for s in out.sections}
    assert "Acme Corp" in sec.get("experience", "") and "Beta Inc" in sec["experience"]
    assert "Python" not in sec["experience"] and "French" not in sec["experience"]
    orgs = [e.get("org") for e in (out.structure_content_tree or {}).get("experience", [])]
    assert "Acme Corp" in orgs and "Beta Inc" in orgs


CORPUS_GHANDI = Path("testinggggggg/CV_GhandiAli.pdf")


@pytest.mark.skipif(not CORPUS_GHANDI.exists(), reason="local-only corpus file")
def test_corpus_two_column_cv(monkeypatch):
    import app.pipeline as pl
    monkeypatch.setattr(config, "column_gutter_detection", True)
    out = pl.run_phase1(CORPUS_GHANDI.read_bytes(), "resume.pdf", "u-ghandi")
    names = [s.name for s in out.sections]
    assert "experience" in names, names
    exp = next(s for s in out.sections if s.name == "experience")
    others = [s for s in out.sections if s.name != "experience"]
    # no other section's lines bleed into experience
    for o in others:
        for line in o.text.splitlines()[1:3]:
            if len(line) > 12:
                assert line not in exp.text


# ---------------- P1-5 OCR environment ----------------

def test_ocr_environment_reports_supported_pair():
    from stages.s2_verify.ocr import ocr_environment
    env = ocr_environment()
    assert env["paddleocr"] and env["paddle"]
    assert env["supported_pair"] is True, env
    assert env["onednn_workaround"] is False, env
