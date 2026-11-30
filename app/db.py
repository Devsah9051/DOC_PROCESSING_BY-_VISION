from __future__ import annotations

import os
from typing import Optional

from psycopg_pool import ConnectionPool

from app.config import config

from pathlib import Path

_pool: Optional[ConnectionPool] = None


def _under_pytest() -> bool:
    import sys
    return "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _load_env_file():
    """Load key-value pairs from .env file into os.environ if not already present.

    No-op under pytest (ADR-041 Phase 0.1): tests must never pick up the dev
    DATABASE_URL from .env. Postgres tests use TEST_DATABASE_URL only.
    """
    if _under_pytest():
        return
    root_env = Path(__file__).resolve().parent.parent / ".env"
    if root_env.exists():
        try:
            for line in root_env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    if key and key not in os.environ:
                        os.environ[key] = val
        except Exception:
            pass


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        _load_env_file()
        url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def seal_key() -> str:
    key = os.environ.get("SEAL_KEY")
    if not key:
        _load_env_file()
        key = os.environ.get("SEAL_KEY")
    if not key:
        raise RuntimeError("SEAL_KEY is not set")
    return key


def create_pool(db_url: str | None = None, **kwargs) -> ConnectionPool:
    global _pool
    url = db_url or database_url()
    kwargs.setdefault("min_size", config.db_pool_min_size)
    kwargs.setdefault("max_size", config.db_pool_max_size)
    kwargs.setdefault("timeout", float(config.db_query_timeout))
    _pool = ConnectionPool(url, **kwargs)
    return _pool


def pool() -> ConnectionPool:
    if _pool is None:
        raise RuntimeError("DB pool not initialised. Call create_pool() in lifespan.")
    return _pool


from contextlib import contextmanager
from app.circuit_breaker import get_db_breaker


@contextmanager
def transaction():
    """Transaction context manager: commit on success, rollback on exception."""
    with pool().connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def db_execute(operation: str, fn, *args, fallback=None, **kwargs):
    """Execute a DB function with circuit breaker + metrics."""
    import time
    from app.observability import record_db_query
    breaker = get_db_breaker()
    t0 = time.monotonic()
    result = breaker.call(fn, *args, fallback=fallback, **kwargs)
    record_db_query(operation, (time.monotonic() - t0) * 1000)
    return result


# ---- queries ----

def cache_get(sha256: str, pipeline_version: str, rules_version: str, parser_build_id: str = ""):
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT output_json FROM resume_cache "
                "WHERE sha256=%s AND pipeline_version=%s AND rules_version=%s AND parser_build_id=%s",
                (sha256, pipeline_version, rules_version, parser_build_id),
            )
            row = cur.fetchone()
            return row[0] if row else None


def cache_insert(sha256: str, pipeline_version: str, rules_version: str, output_json: str, parser_build_id: str = ""):
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO resume_cache (sha256, pipeline_version, rules_version, parser_build_id, output_json) "
                "VALUES (%s,%s,%s,%s,%s) "
                # ADR-045 (D1): a cached output sealed with another day's as_of is
                # stale for new uploads (intake treats it as a miss); the fresh
                # result replaces it. Cache rows are derived data; the audit log
                # keeps every sealed output.
                "ON CONFLICT (sha256, pipeline_version, rules_version, parser_build_id) "
                "DO UPDATE SET output_json = EXCLUDED.output_json, created_at = NOW()",
                (sha256, pipeline_version, rules_version, parser_build_id, output_json),
            )
            conn.commit()


def audit_insert(upload_id: str, sha256: str, status: str, rules: list, quarantine_payload: str | None):
    """Write an audit entry through the append-only log (canonical store).

    governance_audit_log is now a VIEW over append_only_log; all new writes go here.
    Fail closed: any error propagates to the caller.
    """
    import json
    import time

    from app.log import append_log

    entry_payload = {
        "kind": "GATE_DECISION",
        "version_id": None,
        "payload": {
            "upload_id": upload_id,
            "sha256": sha256,
            "status": status,
            "rules": rules if rules else [],
            "quarantine_payload": quarantine_payload,
        },
        "created_at": time.time(),
    }
    append_log("GATE_DECISION", entry_payload["payload"])


# ---- version registry (Section 5.3) ----

def get_version(owner: str, job: str | None, track: str) -> Optional[tuple[str, int]]:
    """Return (version_id, version_seq) if a version already exists for (owner, job, track)."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT version_id, version_seq FROM version_registry "
                "WHERE owner=%s AND job IS NOT DISTINCT FROM %s AND track=%s "
                "ORDER BY version_seq DESC LIMIT 1",
                (owner, job, track),
            )
            row = cur.fetchone()
            return (row[0], row[1]) if row else None


def get_version_by_sha256(sha256: str, track: str) -> Optional[tuple[str, int]]:
    """Return (version_id, version_seq) if a version already exists for (sha256, track)."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT version_id, version_seq FROM version_registry "
                "WHERE sha256=%s AND track=%s "
                "ORDER BY version_seq DESC LIMIT 1",
                (sha256, track),
            )
            row = cur.fetchone()
            return (row[0], row[1]) if row else None


def owner_tag(owner: str) -> str:
    import hashlib
    return hashlib.sha256(str(owner or "").encode("utf-8")).hexdigest()[:8]


def build_version_id(sha256: str | None, owner: str, version_seq: int) -> str:
    """ADR-045 (ADR-044 D1): owner-aware version id. Two owners uploading the
    same file never share a version_id (it is not part of any sealed hash)."""
    return f"{(sha256 or owner)[:16]}:{owner_tag(owner)}:v{version_seq}"


def get_version_for_owner_sha256(owner: str, sha256: str, track: str) -> Optional[tuple[str, int]]:
    """(version_id, version_seq) of THIS owner's row for (sha256, track), if any."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT version_id, version_seq FROM version_registry "
                "WHERE owner=%s AND sha256=%s AND track=%s "
                "ORDER BY version_seq DESC LIMIT 1",
                (owner, sha256, track),
            )
            row = cur.fetchone()
            return (row[0], row[1]) if row else None


def register_version(owner: str, job: str | None, track: str, version_seq: int, outcome: str, sha256: str | None = None) -> bool:
    """Compare-and-swap register a new version. Returns True if we won the CAS.

    Unique keys: (owner, job, track) always; the legacy (sha256, track) until
    scripts/migrations/003_owner_aware_versions.sql replaces it with
    (owner, sha256, track). ON CONFLICT has NO target so the insert works with
    either set of constraints (ADR-045: the old ``ON CONFLICT (sha256, track)``
    raised "no unique or exclusion constraint matching" once 003 had run, so
    every upload ended EXPIRED version_register_error).
    """
    version_id = build_version_id(sha256, owner, version_seq)
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO version_registry (version_id, sha256, track, job, version_seq, owner, outcome) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING "
                "RETURNING version_id",
                (version_id, sha256, track, job, version_seq, owner, outcome),
            )
            row = cur.fetchone()
            conn.commit()
            return row is not None


# ---- transactional outbox (Section 5.3) ----

def outbox_insert(
    aggregate_type: str,
    aggregate_id: str,
    event_type: str,
    payload: dict,
    conn=None,
) -> int:
    """Insert an outbox entry. If conn is provided, uses that connection (enables same-transaction writes)."""
    import json

    if conn is not None:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO outbox (aggregate_type, aggregate_id, event_type, payload) "
                "VALUES (%s,%s,%s,%s) RETURNING id",
                (aggregate_type, aggregate_id, event_type, json.dumps(payload)),
            )
            row = cur.fetchone()
            return row[0]
    with pool().connection() as c:
        with c.cursor() as cur:
            cur.execute(
                "INSERT INTO outbox (aggregate_type, aggregate_id, event_type, payload) "
                "VALUES (%s,%s,%s,%s) RETURNING id",
                (aggregate_type, aggregate_id, event_type, json.dumps(payload)),
            )
            row = cur.fetchone()
            c.commit()
            return row[0]


def outbox_claim_pending(limit: int = 10) -> list[dict]:
    """Claim pending outbox entries for processing. Returns claimed rows."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox "
                "SET status = 'processing', attempts = attempts + 1 "
                "WHERE id IN ("
                "    SELECT id FROM outbox "
                "    WHERE status = 'pending' "
                "    ORDER BY created_at ASC "
                "    LIMIT %s FOR UPDATE SKIP LOCKED"
                ") "
                "RETURNING id, aggregate_type, aggregate_id, event_type, payload, attempts",
                (limit,),
            )
            rows = cur.fetchall()
            conn.commit()
            return [
                {
                    "id": r[0],
                    "aggregate_type": r[1],
                    "aggregate_id": r[2],
                    "event_type": r[3],
                    "payload": r[4] if isinstance(r[4], dict) else __import__("json").loads(r[4]),
                    "attempts": r[5],
                }
                for r in rows
            ]


def outbox_mark_done(outbox_id: int, result_payload: dict | None = None) -> None:
    """Mark an outbox entry as done, optionally storing a result payload."""
    import json

    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox SET status = 'done', processed_at = NOW(), payload = COALESCE(%s::jsonb, payload) "
                "WHERE id = %s",
                (json.dumps(result_payload) if result_payload is not None else None, outbox_id),
            )
            conn.commit()


def outbox_mark_failed(outbox_id: int, error: str) -> None:
    """Mark an outbox entry as failed with an error message."""
    import json

    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox SET status = 'failed', processed_at = NOW(), error = %s WHERE id = %s",
                (error, outbox_id),
            )
            conn.commit()


# ---- scan results ----

def scan_result_insert(sha256: str, file_type: str, scan_engine: str, infected: bool, threat_name: str | None, payload: dict | None = None) -> None:
    import json

    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO scan_results (sha256, file_type, scan_engine, infected, threat_name, payload) "
                "VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (sha256) DO UPDATE SET "
                "  file_type = EXCLUDED.file_type, "
                "  scan_engine = EXCLUDED.scan_engine, "
                "  infected = EXCLUDED.infected, "
                "  threat_name = EXCLUDED.threat_name, "
                "  scanned_at = NOW(), "
                "  payload = EXCLUDED.payload",
                (sha256, file_type, scan_engine, infected, threat_name, json.dumps(payload) if payload else None),
            )
            conn.commit()


def scan_result_get(sha256: str) -> dict | None:
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT sha256, file_type, scan_engine, infected, threat_name, scanned_at, payload "
                "FROM scan_results WHERE sha256 = %s",
                (sha256,),
            )
            row = cur.fetchone()
            if not row:
                return None
            import json
            return {
                "sha256": row[0],
                "file_type": row[1],
                "scan_engine": row[2],
                "infected": row[3],
                "threat_name": row[4],
                "scanned_at": row[5].isoformat() if row[5] else None,
                "payload": json.loads(row[6]) if row[6] else None,
            }


def scan_result_insert_full(
    sha256: str,
    file_type: str,
    original_size: int,
    sanitized_size: int,
    scan_engine: str,
    infected: bool,
    threat_name: str | None,
    findings: list[dict] | None = None,
    cdr_applied: bool = False,
    cdr_method: str | None = None,
    sanitized_sha256: str | None = None,
    payload: dict | None = None,
) -> None:
    import json

    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO scan_results (sha256, file_type, scan_engine, infected, threat_name, payload) "
                "VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (sha256) DO UPDATE SET "
                "  file_type = EXCLUDED.file_type, "
                "  scan_engine = EXCLUDED.scan_engine, "
                "  infected = EXCLUDED.infected, "
                "  threat_name = EXCLUDED.threat_name, "
                "  scanned_at = NOW(), "
                "  payload = EXCLUDED.payload",
                (
                    sha256,
                    file_type,
                    scan_engine,
                    infected,
                    threat_name,
                    json.dumps({
                        "original_size": original_size,
                        "sanitized_size": sanitized_size,
                        "sanitized_sha256": sanitized_sha256,
                        "findings": findings or [],
                        "cdr_applied": cdr_applied,
                        "cdr_method": cdr_method,
                        **(payload or {}),
                    }),
                ),
            )
            conn.commit()


# ---- ADR-039 P3-17: job results survive restarts (NEW table, additive) ----
JOB_RESULTS_DDL = """
CREATE TABLE IF NOT EXISTS job_results (
    job_id TEXT PRIMARY KEY,
    upload_id TEXT,
    sha256 TEXT,
    status TEXT NOT NULL,
    output_json TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


def job_result_insert(job_id: str, upload_id: str, sha256: str, status: str, output_json: str | None) -> None:
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(JOB_RESULTS_DDL)
            cur.execute(
                "INSERT INTO job_results (job_id, upload_id, sha256, status, output_json) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (job_id) DO UPDATE SET status=EXCLUDED.status, "
                "output_json=EXCLUDED.output_json",
                (job_id, upload_id, sha256, status, output_json),
            )
        conn.commit()


def job_result_get(job_id: str):
    """Return (status, output_json) for a persisted job, else None."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(JOB_RESULTS_DDL)
            cur.execute("SELECT status, output_json FROM job_results WHERE job_id=%s", (job_id,))
            row = cur.fetchone()
        conn.commit()
    return (row[0], row[1]) if row else None
