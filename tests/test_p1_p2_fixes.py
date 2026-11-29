"""Regression tests for the P1/P2 architecture-review fixes."""
from __future__ import annotations

import asyncio

import pytest

from app.schemas import WordRecord


# ---------------------------------------------------------------------------
# P1-9: pre-gate ordering, lifecycle states, version_seq, cache key
# ---------------------------------------------------------------------------
class _Superseded:
    def __init__(self):
        self.seen_seq = None

    def is_latest_version(self, sha256, version_seq):
        self.seen_seq = version_seq
        return False


def test_pre_gate_medium_finding_does_not_skip_version_check(monkeypatch):
    import stages.s3_govern as s3
    from app.config import config
    svc = _Superseded()
    monkeypatch.setattr(s3, "get_version_service", lambda cfg: svc)
    res = s3.govern_pre("u", "sha", config, [{"rule_id": "YARA_X", "severity": "Medium"}], version_seq=3)
    assert res["proceed"] is False
    assert res["state"] == "SUPERSEDED"
    assert svc.seen_seq == 3


@pytest.mark.parametrize("runner", ["sync", "async"])
def test_superseded_is_lifecycle_state_not_failed(runner, clean_pdf, monkeypatch):
    import app.pipeline as pl
    import stages.s3_govern as s3
    svc = _Superseded()
    monkeypatch.setattr(s3, "get_version_service", lambda cfg: svc)
    audits = []
    monkeypatch.setattr(pl, "audit_insert", lambda uid, sha, tier, rules, payload=None: audits.append(tier))
    if runner == "sync":
        out = pl.run_phase1(clean_pdf, "r.pdf", "u-sup")
    else:
        out = asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u-sup"))
    assert out.verdict.status == "SUPERSEDED"
    assert audits == ["SUPERSEDED"]
    assert svc.seen_seq is not None


def test_cache_written_and_read_with_same_parser_build_id(clean_pdf, monkeypatch):
    import app.pipeline as pl
    import stages.s5_normalise as s5
    import stages.s3_govern as s3
    from app.hash import parser_build_id
    from app.config import config
    import stages.s1_intake as s1
    writes, reads, pre_reads = [], [], []
    monkeypatch.setattr(s5, "cache_insert", lambda sha, pv, rv, js, pbid="": writes.append(pbid))
    monkeypatch.setattr(s1, "cache_get", lambda sha, pv, rv, pbid="": reads.append(pbid))
    monkeypatch.setattr(s3.db, "cache_get", lambda sha, pv, rv, pbid="": pre_reads.append(pbid))
    pl.run_phase1(clean_pdf, "r.pdf", "u-cache")
    expected = parser_build_id(config)
    # ADR-039 P3-20: ONE cache read per upload (Stage 1), reused by the pre-gate
    assert expected and writes == [expected] and reads == [expected] and pre_reads == []


def test_parser_build_id_changes_with_structure_flags(monkeypatch):
    from app.hash import parser_build_id
    from app.config import config
    a = parser_build_id(config)
    monkeypatch.setattr(config, "structure_content_tree_enabled", not config.structure_content_tree_enabled)
    assert parser_build_id(config) != a


# ---------------------------------------------------------------------------
# P1-10: rule flags
# ---------------------------------------------------------------------------
from stages.s4_structure import extract_structure, WordIndex, Line, _is_heading_line  # noqa: E402

AS_OF_2025 = 1735689600  # 2025-01-01


def _words_from_text(text):
    recs, wid, y = [], 0, 72.0
    for line in text.splitlines():
        x = 72.0
        for w in line.split():
            recs.append(WordRecord(word_id=f"w{wid}", page=1, bbox=[x, y, x + 6 * len(w), y + 10],
                                   text=w, source="text_layer", visible=True))
            x += 6 * len(w) + 5
            wid += 1
        y += 14.0
    return recs


def _run(text, **kw):
    return extract_structure(text, _words_from_text(text), track="resume", **kw)


def test_title_case_alone_is_not_heading():
    from app.config import config
    line = Line(text="Python Developer", size_max=10.0, bold_ratio=0.0)
    assert _is_heading_line(line, 10.0, config) is False
    big = Line(text="Python Developer", size_max=14.0, bold_ratio=0.0)
    assert _is_heading_line(big, 10.0, config) is True


def test_r10_uses_end_to_next_start():
    # Jan-Dec 2020 then Jan 2021: start->start is 366 days, but the real gap is 1 month
    res = _run("Contact\nExperience\nJan 2020 - Dec 2020\nJan 2021 - Present\n", uploaded_at=AS_OF_2025)
    assert "R10_GAP_IN_EMPLOYMENT" not in res.rule_flags
    res = _run("Contact\nExperience\nJan 2020 - Jun 2020\nJan 2022 - Present\n", uploaded_at=AS_OF_2025)
    assert "R10_GAP_IN_EMPLOYMENT" in res.rule_flags


def test_r10_overlapping_ranges_are_not_gaps():
    res = _run("Experience\nJan 2015 - Dec 2022\nMar 2018 - Jun 2018\nJan 2023 - Present\n", uploaded_at=AS_OF_2025)
    assert "R10_GAP_IN_EMPLOYMENT" not in res.rule_flags


def test_r9_end_before_start_per_interval():
    res = _run("Experience\nJun 2021 - Jan 2020\n", uploaded_at=AS_OF_2025)
    assert "R9_END_BEFORE_START" in res.rule_flags
    assert any(f.name == "date:end_before_start" for f in res.fields)
    # Reverse-chronological resumes are normal: no R9
    res = _run("Experience\nJan 2022 - Present\nJan 2019 - Dec 2021\n", uploaded_at=AS_OF_2025)
    assert "R9_END_BEFORE_START" not in res.rule_flags


def test_year_only_ranges_matched():
    res = _run("Education\nMaster, Rennes 2021 – 2024\nLicence 2018-2021\n", uploaded_at=AS_OF_2025)
    raws = {(d.start, d.end) for d in res.date_intervals}
    assert ("2021-01-01", "2024-01-01") in raws
    assert ("2018-01-01", "2021-01-01") in raws


def test_r8_uses_as_of_not_today():
    text = "Experience\nStarted 05/06/2024\n"
    # as_of 2024-01-01 -> 2024-06-05 / 2024-05-06 is in the future
    assert "R8_DATE_IN_FUTURE" in _run(text, uploaded_at=1704067200).rule_flags
    # as_of 2025-01-01 -> not in the future
    assert "R8_DATE_IN_FUTURE" not in _run(text, uploaded_at=AS_OF_2025).rule_flags
    # no as_of -> not evaluated (deterministic)
    assert "R8_DATE_IN_FUTURE" not in _run(text).rule_flags


# ---------------------------------------------------------------------------
# P1-11: honest ledger
# ---------------------------------------------------------------------------
def _ledger(res):
    return next(e["payload"] for e in res.conservation_ledger if e["event"] == "conservation_line_char_level")


def test_ledger_counts_dropped_furniture_as_unplaced(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    recs = []
    for page in (1, 2):
        recs.append(WordRecord(word_id=f"f{page}", page=page, bbox=[72, 30, 180, 40], text="CONFIDENTIAL",
                               source="text_layer", visible=True, size=10.0))
        recs.append(WordRecord(word_id=f"h{page}", page=page, bbox=[72, 100, 160, 114], text="Experience" if page == 1 else "Skills",
                               source="text_layer", visible=True, size=10.0))
        recs.append(WordRecord(word_id=f"b{page}", page=page, bbox=[72, 130, 160, 140], text="Python" if page == 1 else "Docker",
                               source="text_layer", visible=True, size=10.0))
    res = extract_structure("CONFIDENTIAL\nExperience\nPython\nCONFIDENTIAL\nSkills\nPython\n", recs)
    led = _ledger(res)
    assert led["unplaced_chars"] == 2 * len("CONFIDENTIAL")
    assert led["placed_chars"] + led["unplaced_chars"] == led["total_chars"]
    assert len(led["unplaced_line_indices"]) == 2


def test_ledger_all_placed_when_nothing_dropped(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    res = _run("Jane Doe\nExperience\nPython dev\n")
    led = _ledger(res)
    assert led["unplaced_chars"] == 0 and led["placed_chars"] == led["total_chars"] > 0


# ---------------------------------------------------------------------------
# P1-12: exact word links only
# ---------------------------------------------------------------------------
def test_word_index_exact_only():
    recs = [
        WordRecord(word_id="a", page=1, bbox=[0, 0, 10, 10], text="Javascript", source="t", visible=True),
        WordRecord(word_id="b", page=1, bbox=[20, 0, 30, 10], text="Jan", source="t", visible=True),
        WordRecord(word_id="c", page=1, bbox=[40, 0, 60, 10], text="2020,", source="t", visible=True),
    ]
    idx = WordIndex(recs)
    assert idx.lookup("java") == (None, [])           # no substring fallback
    assert idx.lookup("javascript")[0] == "a"         # case-insensitive exact
    wid, bbox = idx.find("Jan 2020")                  # multi-word: every part exact
    assert wid == "b" and bbox == [20, 0, 60, 10]
    assert idx.find("Jan 2021") == (None, [])


def test_french_and_year_dates_parse():
    from stages.s4_structure import _parse_date_raw
    assert str(_parse_date_raw("Mai 2020")) == "2020-05-01"
    assert str(_parse_date_raw("Janvier 2021")) == "2021-01-01"
    assert str(_parse_date_raw("Sept. 2019")) == "2019-09-01"
    assert str(_parse_date_raw("2021")) == "2021-01-01"


# ---------------------------------------------------------------------------
# P2: manipulation flags M1-M5 mapping
# ---------------------------------------------------------------------------
def _mflags(flags):
    from stages.s4_structure import _manipulation_flags_for_word
    wr = WordRecord(word_id="w", page=1, bbox=[0, 0, 1, 1], text="x", source="t", visible=False, flags=flags)
    return [m.flag_id for m in _manipulation_flags_for_word(wr)]


def test_m1_m4_not_double_counted():
    assert _mflags(["invisible"]) == ["M1_HIDDEN_TEXT"]
    assert _mflags(["INVISIBLE_OPACITY", "NOT_VISIBLE"]) == ["M1_HIDDEN_TEXT"]
    assert _mflags(["NOT_VISIBLE"]) == ["M4_TEXT_OUTSIDE_VISIBLE"]
    assert _mflags(["not_visible"]) == ["M4_TEXT_OUTSIDE_VISIBLE"]


def test_m2_m3_fire_from_stage2_rule_ids():
    assert _mflags(["COVERED_BY_SHAPE"]) == ["M3_OVERLAPPING_BBOX"]
    assert _mflags(["FONT_ANOMALY"]) == ["M2_REMAPPED_GLYPH"]
    assert _mflags(["PRIVATE_USE", "FONT_ANOMALY"]) == ["M2_REMAPPED_GLYPH"]  # once per family
    assert _mflags(["font_anomaly"]) == ["M5_ANOMALOUS_FONT_MAP"]  # legacy free-text flag kept


# ---------------------------------------------------------------------------
# P2: Stage 4/5 flags feed the verdict (flag-gated, ADR-032 cap)
# ---------------------------------------------------------------------------
def _sr(mflags=(), rule_flags=()):
    from types import SimpleNamespace
    from app.schemas import ManipulationFlag
    return SimpleNamespace(
        manipulation_flags=[ManipulationFlag(flag_id=m, rule_id=m, evidence="e", severity="High") for m in mflags],
        rule_flags=list(rule_flags),
    )


def test_structure_feed_off_by_default():
    import app.pipeline as pl
    from app.config import Config
    from app.schemas import Verdict
    assert Config().structure_flags_feed_verdict is False
    assert Config.load().structure_flags_feed_verdict is False
    v = Verdict(status="CLEAN", score=0.0)
    assert pl._apply_structure_feed(v, None, _sr(["M3_OVERLAPPING_BBOX"]), [])[0] is v


def test_structure_feed_lifts_clean_to_review_only(monkeypatch):
    import app.pipeline as pl
    from app.schemas import Verdict, FileState
    monkeypatch.setattr(pl.config, "structure_flags_feed_verdict", True)
    fs = FileState(risk_tier="CLEAN")
    v, fs2 = pl._apply_structure_feed(Verdict(status="CLEAN", score=0.0), fs, _sr(["M3_OVERLAPPING_BBOX"], ["R9_END_BEFORE_START", "F2_INCONSISTENT_FONT_SIZES"]), [])
    assert v.status == "REVIEW" and fs2.risk_tier == "REVIEW"
    assert {"M3_OVERLAPPING_BBOX", "R9_END_BEFORE_START"} <= set(v.rules)
    assert "F2_INCONSISTENT_FONT_SIZES" not in v.rules  # formatting rules weigh 0
    assert fs.risk_tier == "CLEAN"  # input not mutated
    # many flags never reach QUARANTINE
    v, _ = pl._apply_structure_feed(Verdict(status="REVIEW", score=3.0), None,
                                    _sr(["M1_HIDDEN_TEXT", "M2_REMAPPED_GLYPH", "M3_OVERLAPPING_BBOX", "M4_TEXT_OUTSIDE_VISIBLE"]), [])
    assert v.status == "REVIEW"


def test_structure_feed_end_to_end_is_sealed(clean_pdf, monkeypatch):
    import app.pipeline as pl
    from app.verifier import verify_l1_integrity
    monkeypatch.setattr(pl.config, "structure_flags_feed_verdict", True)
    monkeypatch.setattr(pl, "_apply_structure_feed",
                        lambda v, fs, sr, sk, _o=pl._apply_structure_feed, **kw: _o(v, fs, _sr(["M3_OVERLAPPING_BBOX"]), sk, **kw))
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-feed")
    assert out.verdict.status == "REVIEW"
    assert verify_l1_integrity(out).passed


# ---------------------------------------------------------------------------
# P2: proposer agreement is computed, not hard-coded
# ---------------------------------------------------------------------------
def test_proposer_agreement_computed(monkeypatch):
    import app.config as c
    monkeypatch.setattr(c.config, "structure_proposer_enabled", True)
    monkeypatch.setattr(c.config, "structure_layout_enabled", True)
    text = "Jane Doe\nExperience\nDid things\nSkills\nPython\n"
    res = extract_structure(text, _words_from_text(text))
    assert res.proposer["agreed"] is True and res.proposer["agreement"] == 1.0
    # primary sees an Education heading the proposer can't (clean_text lacks it)
    res = extract_structure("Jane Doe\nExperience\nDid things\n", _words_from_text(text.replace("Skills", "Education")))
    assert res.proposer["agreed"] is False
    assert res.proposer["agreement_gate"] == "failed"
    assert res.proposer["only_in_primary"] == ["education"]


# ---------------------------------------------------------------------------
# P2: one engine for sync + async (no drift)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["pdf", "txt"])
def test_sync_async_identical_sealed_output(kind, clean_pdf):
    import app.pipeline as pl
    data, name = (clean_pdf, "r.pdf") if kind == "pdf" else (b"Jane Doe\n\nSkills\nPython, SQL\n", "r.txt")
    a = pl.run_phase1(data, name, "u-par")
    b = asyncio.run(pl.run_phase1_async(data, name, "u-par"))
    assert a.report_hash == b.report_hash
    assert a.model_dump(exclude={"timings_ms", "signature"}) == b.model_dump(exclude={"timings_ms", "signature"})


def test_async_honours_pre_gate_cache_hit(clean_pdf, monkeypatch):
    import app.pipeline as pl
    import stages.s3_govern as s3
    cached = pl.run_phase1(clean_pdf, "r.pdf", "u-c1").model_dump()
    import stages.s1_intake as s1
    import app.log as log_mod
    cached["verdict"]["reasons"] = ["from-cache"]
    # ADR-039 P3-20: the single cache read is Stage 1's; the hit is audited
    monkeypatch.setattr(s1, "cache_get", lambda *a, **k: cached)
    events = []
    monkeypatch.setattr(log_mod, "_write_entries", lambda entries: events.extend(entries))
    out = asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u-c2"))
    assert out.verdict.reasons == ["from-cache"]
    hits = [e for e in events if e["entry_payload"]["payload"].get("decision") == "CACHE_HIT"]
    assert len(hits) == 1 and hits[0]["entry_payload"]["payload"]["tier"]


def test_stage2_exception_is_failed_in_both_drivers(clean_pdf, monkeypatch):
    import app.pipeline as pl

    def boom(*a, **k):
        raise RuntimeError("s2 down")

    async def aboom(*a, **k):
        raise RuntimeError("s2 down")
    monkeypatch.setattr(pl, "verify_pages", boom)
    monkeypatch.setattr(pl, "verify_pages_async", aboom)
    assert pl.run_phase1(clean_pdf, "r.pdf", "u").verdict.status == "FAILED"
    assert asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u")).verdict.status == "FAILED"
