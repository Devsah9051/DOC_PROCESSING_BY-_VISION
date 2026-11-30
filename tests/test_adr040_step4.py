"""ADR-040 step 4: remaining ADR-039 items (near-dup hash, unified scoring,
reliability) + Postgres-marked tests (skipped when the DB is unreachable).

Postgres tests run in a throwaway schema so the real append-only audit log
is never touched."""
from __future__ import annotations

import asyncio
import io
import os
import time
import uuid

import pytest

from app.config import config
from app.schemas import Verdict, Finding


# ---------------- near-duplicate receives the real clean hash ----------------

def test_near_dup_receives_real_clean_hash_and_lifts_clean_to_review(monkeypatch):
    import stages.s3_govern as s3
    seen = {}

    class Svc:
        def is_near_duplicate(self, sha256, clean_hash):
            seen["clean"] = clean_hash
            return True, "dup of earlier upload"
    monkeypatch.setattr(s3, "get_near_dup_service", lambda cfg: Svc())
    monkeypatch.setattr(s3, "append_log", lambda *a, **k: None)
    v = Verdict(status="CLEAN", score=0.0, rules=[], reasons=[])
    r = s3.govern_post("u", "sha", v, None, scan_findings=[], cdr_applied=False, clean_artifact_sha256="ca-123")
    assert seen["clean"] == "ca-123"
    assert r["file_state"].risk_tier == "REVIEW" and r["file_state"].parse_status == "REVIEW_HOLD"
    assert r["proceed"] is True


def test_pipeline_passes_clean_artifact_hash(clean_pdf, monkeypatch):
    import app.pipeline as pl
    seen = {}
    orig = pl.govern_post

    def spy(*a, **k):
        seen["ca"] = k.get("clean_artifact_sha256")
        return orig(*a, **k)
    monkeypatch.setattr(pl, "govern_post", spy)
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-nd")
    assert seen["ca"] and seen["ca"] == out.clean_artifact_sha256


# ---------------- unified scoring ----------------

FIXTURE_FLAGS = [
    [("TINY_FONT", "x", "medium", 1)],
    [("MISMATCH", "x", "medium", 1)],
    [("LOW_CONTRAST", "x", "low", 1), ("BIDI_CHAR", "x", "low", 1)],
    [("NOT_VISIBLE", "x", "high", 1)],
    [("TEXT_SOURCE", "x", "high", 1), ("MISMATCH", "x", "medium", 2)],
]


@pytest.mark.parametrize("flags", FIXTURE_FLAGS)
def test_unified_scoring_matches_stage2_total(flags, monkeypatch):
    import stages.s3_govern as s3
    from stages.s2_verify.verdict_engine import compute_verdict
    monkeypatch.setattr(s3, "append_log", lambda *a, **k: None)
    monkeypatch.setattr(config, "unified_scoring", True)
    v = compute_verdict(flags, False, 0.0, config.weights)
    total, tier, _ = s3.compute_suspicion_unified(list(v.findings))
    assert total == v.score
    r = s3.govern_post("u", "sha", v, None, scan_findings=[], cdr_applied=False)
    assert f"unified_score={v.score:.2f}" in r["reason"] or r["proceed"]
    if v.status == "QUARANTINE":  # never downgrades a Stage 2 QUARANTINE
        assert r["file_state"].risk_tier == "QUARANTINE"


def test_unified_scoring_off_by_default():
    assert config.unified_scoring is False


def test_flag_defaults_match_yaml():
    import yaml
    from app.config import Config
    data = yaml.safe_load(open("config/config.yaml", encoding="utf-8"))
    for key in ("unified_scoring", "ocr_audit_min_one_page", "job_ttl_seconds"):
        assert data[key] == getattr(Config(), key), key


# ---------------- upload size cap ----------------

def test_upload_over_max_bytes_is_413_and_never_reaches_intake(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    import app.pipeline as pl
    called = []
    monkeypatch.setattr(pl, "intake", lambda *a, **k: called.append(1))
    monkeypatch.setattr(config, "max_bytes", 1000)
    client = TestClient(main.app)
    r = client.post("/upload", files={"file": ("big.pdf", b"%PDF-" + b"x" * 1001, "application/pdf")})
    assert r.status_code == 413
    r = client.post("/phase1", data={"upload_id": "u"}, files={"file": ("big.pdf", b"x" * 1001, "application/pdf")})
    assert r.status_code == 413
    assert called == []


def test_read_capped_streams_in_chunks():
    import app.main as main

    class F:
        def __init__(self, n):
            self.left = n
            self.reads = 0

        async def read(self, size=-1):
            self.reads += 1
            take = min(size, self.left)
            self.left -= take
            return b"a" * take
    f = F(10 * main.UPLOAD_CHUNK)
    with pytest.raises(Exception) as ei:
        asyncio.run(main.read_capped(f, 2 * main.UPLOAD_CHUNK))
    assert getattr(ei.value, "status_code", None) == 413
    assert f.reads == 3  # stopped as soon as the cap was exceeded


# ---------------- background jobs ----------------

def test_job_task_kept_until_done_and_evicted_after_ttl(monkeypatch):
    import app.jobs as jobs
    from app import db
    persisted = {}
    monkeypatch.setattr(db, "job_result_insert", lambda *a: persisted.setdefault("row", a))

    async def fake_run(self, job, file_bytes, filename, upload_id):
        await asyncio.sleep(0.05)
        job.status = "complete"
        job.result = {"ok": True}
        job.finished_at = time.time()
        await self._persist(job)

    monkeypatch.setattr(jobs.JobManager, "run_pipeline", fake_run)

    async def scenario():
        jm = jobs.JobManager()
        job = jm.create_job("a.pdf", "application/pdf", 3, b"abc")
        task = jm.start(job, b"abc", "a.pdf", "u1")
        assert task in jm._tasks  # strong reference while running
        await task
        await asyncio.sleep(0)
        assert task not in jm._tasks  # dropped when done
        monkeypatch.setattr(config, "job_ttl_seconds", 1)
        assert jm.evict_expired(now=time.time() + 5) == 1
        assert jm.get_job(job.job_id) is None
        return job
    job = asyncio.run(scenario())
    assert persisted["row"][0] == job.job_id and persisted["row"][3] == "complete"


def test_result_endpoint_reads_persisted_result(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    import app.db as db
    monkeypatch.setattr(db, "job_result_get", lambda jid: ("complete", '{"report_hash": "rh"}') if jid == "gone" else None)
    client = TestClient(main.app)
    r = client.get("/jobs/gone/result")
    assert r.status_code == 200 and r.json()["report_hash"] == "rh"
    assert client.get("/jobs/nope/result").status_code == 404


# ---------------- non-blocking endpoints ----------------

@pytest.mark.parametrize("path", ["/health", "/audit/log"])
def test_endpoints_do_not_block_the_loop(path, monkeypatch):
    import app.main as main
    import app.log as log_mod

    def slow(*a, **k):
        time.sleep(0.6)
        return [] if a and isinstance(a[0], int) else True
    monkeypatch.setattr(main, "_db_ping", lambda: time.sleep(0.6))
    monkeypatch.setattr(main, "verify_chain", lambda: (time.sleep(0.6), True)[1])
    monkeypatch.setattr(main, "get_log_chain", lambda n: (time.sleep(0.6), [])[1])

    async def scenario():
        ticks = 0
        stop = False

        async def heartbeat():
            nonlocal ticks
            while not stop:
                ticks += 1
                await asyncio.sleep(0.05)
        hb = asyncio.create_task(heartbeat())
        fn = main.health if path == "/health" else main.audit_log
        await fn()
        stop = True
        await hb
        return ticks
    assert asyncio.run(scenario()) >= 8


# ---------------- one log transaction per upload ----------------

def test_one_log_transaction_per_upload(clean_pdf, monkeypatch):
    import app.pipeline as pl
    import app.log as log_mod
    import app.db as db
    writes = []
    monkeypatch.setattr(log_mod, "_write_entries", lambda entries: writes.append(list(entries)))
    # real audit_insert path -> append_log (buffered)
    from importlib import reload
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-batch")
    assert out.verdict.status in ("CLEAN", "REVIEW")
    assert len(writes) == 1 and len(writes[0]) >= 1
    kinds = [e["kind"] for e in writes[0]]
    assert "GATE_DECISION" in kinds
    asyncio.run(pl.run_phase1_async(clean_pdf, "r.pdf", "u-batch-a"))
    assert len(writes) == 2


def test_log_flush_failure_fails_closed(clean_pdf, monkeypatch):
    import app.pipeline as pl
    import app.log as log_mod

    def down(entries):
        raise RuntimeError("db down")
    monkeypatch.setattr(log_mod, "_write_entries", down)
    out = pl.run_phase1(clean_pdf, "r.pdf", "u-down")
    assert out.verdict.status == "FAILED"
    assert any("audit_log_unavailable" in r for r in out.verdict.reasons)


# =====================================================================
# Postgres-marked tests (real DB, throwaway schema)
# =====================================================================

def _db_url():
    # ADR-041 Phase 0.1: TEST_DATABASE_URL only (skip if unset, fail unless *_test)
    from tests.pg_guard import test_database_url
    return test_database_url()


def _reachable(url) -> bool:
    if not url:
        return False
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=3) as c:
            c.execute("SELECT 1")
        return True
    except Exception:
        return False


@pytest.fixture
def pg_schema(monkeypatch):
    url = _db_url()
    if not _reachable(url):
        pytest.skip("PostgreSQL unreachable")
    import psycopg
    from psycopg_pool import ConnectionPool
    from app import db
    import scripts.init_db as init_db
    schema = f"egca_test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(url) as c:
        c.execute(f'CREATE SCHEMA "{schema}"')
        c.execute(f'SET search_path TO "{schema}"')
        c.execute(init_db.SCHEMA)
        c.commit()
    pool = ConnectionPool(url, min_size=1, max_size=2, kwargs={"options": f"-c search_path={schema}"}, open=True)
    monkeypatch.setattr(db, "pool", lambda: pool)
    try:
        yield pool
    finally:
        pool.close()
        with psycopg.connect(url) as c:
            c.execute(f'DROP SCHEMA "{schema}" CASCADE')
            c.commit()


pytestmark_pg = pytest.mark.postgres


@pytest.mark.postgres
def test_pg_cache_with_parser_build_id(pg_schema):
    from app import db
    db.cache_insert("sha1", "1.2.0", "1.0.0", '{"a": 1}', "pbid-A")
    assert db.cache_get("sha1", "1.2.0", "1.0.0", "pbid-A") is not None
    assert db.cache_get("sha1", "1.2.0", "1.0.0", "pbid-B") is None


@pytest.mark.postgres
def test_pg_scan_result_insert_full(pg_schema):
    from app import db
    db.scan_result_insert_full("sha2", "pdf", 10, 0, "raw+yara+cdr", True, "YARA_X",
                               findings=[{"rule_id": "YARA_X", "severity": "High"}])
    with pg_schema.connection() as c:
        row = c.execute("SELECT infected, threat_name FROM scan_results WHERE sha256='sha2'").fetchone()
    assert row == (True, "YARA_X")


@pytest.mark.postgres
def test_pg_audit_insert_through_append_log(pg_schema):
    from app import db
    from app.log import verify_chain, get_log_chain
    db.audit_insert("u1", "sha3", "CLEAN", ["R"], None)
    entries = get_log_chain(5)
    assert entries and entries[0]["kind"] == "GATE_DECISION"
    assert verify_chain()


@pytest.mark.postgres
def test_pg_every_log_entry_kind(pg_schema):
    from app.log import append_log, verify_chain, LOG_ENTRY_KINDS, get_log_chain
    for kind in sorted(LOG_ENTRY_KINDS):
        append_log(kind, {"k": kind})
    assert {e["kind"] for e in get_log_chain(100)} == LOG_ENTRY_KINDS
    assert verify_chain()
    with pytest.raises(ValueError):
        append_log("NOT_A_KIND", {})


@pytest.mark.postgres
def test_pg_append_log_many_matches_unbatched_chain(pg_schema):
    from app.log import append_log, append_log_many, verify_chain, get_log_chain
    append_log("CHECKPOINT", {"i": 0})
    hashes = append_log_many([("GATE_DECISION", {"i": 1}), ("SEAL", {"i": 2}), ("CHECKPOINT", {"i": 3})])
    append_log("CHECKPOINT", {"i": 4})
    chain = list(reversed(get_log_chain(10)))
    assert [e["payload"]["payload"]["i"] for e in chain] == [0, 1, 2, 3, 4]
    assert [e["entry_hash"] for e in chain[1:4]] == hashes
    for prev, cur in zip(chain, chain[1:]):
        assert cur["prev_hash"] == prev["entry_hash"]
    assert verify_chain()


@pytest.mark.postgres
def test_pg_job_results(pg_schema):
    from app import db
    db.job_result_insert("job-1", "u1", "sha", "complete", '{"x": 1}')
    assert db.job_result_get("job-1") == ("complete", '{"x": 1}')
    db.job_result_insert("job-1", "u1", "sha", "error", '{"error": "e"}')
    assert db.job_result_get("job-1")[0] == "error"
    assert db.job_result_get("missing") is None
