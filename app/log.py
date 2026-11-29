from __future__ import annotations

from typing import Any, Optional

from app import db
from app.hash import log_hash


LOG_ENTRY_KINDS = {
    "GATE_DECISION",
    "SEAL",
    "FILE_STATE_UPDATE",
    "HUMAN_DECISION",
    "TOMBSTONE",
    "CHECKPOINT",
    "DB_ERROR",
    # additive (ADR-038): events the pipeline already emits
    "PIPELINE_FAILED",
    "VERIFIER_RESULT",
    "STRUCTURE_FEED",
}


def _ensure_log_table(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS append_only_log (
                id BIGSERIAL PRIMARY KEY,
                entry_hash TEXT NOT NULL UNIQUE,
                prev_hash TEXT NOT NULL,
                kind TEXT NOT NULL,
                version_id TEXT,
                payload_json TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                signature TEXT
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_append_only_log_kind ON append_only_log(kind)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_append_only_log_version ON append_only_log(version_id)"
        )


def _get_last_hash(conn) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT entry_hash FROM append_only_log ORDER BY id DESC LIMIT 1"
        )
        row = cur.fetchone()
        return row[0] if row else "0" * 64


# ---- ADR-039 P3-19: one log transaction per upload ----
import contextvars as _cv
from contextlib import contextmanager as _contextmanager

_BATCH: "_cv.ContextVar[LogBatch | None]" = _cv.ContextVar("egca_log_batch", default=None)


class LogBatch:
    """Entries buffered for ONE upload; flushed in one transaction."""

    def __init__(self) -> None:
        self.entries: list[dict] = []


@_contextmanager
def batching(batch: "LogBatch | None"):
    """While active, append_log() buffers into `batch` instead of writing."""
    token = _BATCH.set(batch)
    try:
        yield batch
    finally:
        _BATCH.reset(token)


def _prepare_entry(kind: str, payload: dict, version_id: Optional[str], signature: Optional[str]) -> dict:
    if kind not in LOG_ENTRY_KINDS:
        raise ValueError(f"invalid log entry kind: {kind}")
    from datetime import datetime, timezone
    created_at = datetime.now(timezone.utc)
    entry_payload = {
        "kind": kind,
        "version_id": version_id,
        "payload": payload,
        "created_at": created_at.isoformat(),
    }
    return {
        "entry_hash": log_hash(entry_payload),
        "kind": kind,
        "version_id": version_id,
        "entry_payload": entry_payload,
        "created_at": created_at,
        "signature": signature,
    }


def _write_entries(prepared: list[dict]) -> None:
    """Write entries in ONE transaction under the advisory lock, chaining each
    entry's prev_hash to the previous one (same chain as single writes)."""
    import json
    if not prepared:
        return
    with db.pool().connection() as conn:
        with conn.cursor() as cur:
            # Single-writer guard: advisory transaction lock
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('egca_log'))")
            _ensure_log_table(conn)
            prev_hash = _get_last_hash(conn)
            for e in prepared:
                cur.execute(
                    """
                    INSERT INTO append_only_log
                        (entry_hash, prev_hash, kind, version_id, payload_json, created_at, signature)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        e["entry_hash"],
                        prev_hash,
                        e["kind"],
                        e["version_id"],
                        json.dumps(e["entry_payload"], sort_keys=True),
                        e["created_at"],
                        e["signature"],
                    ),
                )
                prev_hash = e["entry_hash"]
        conn.commit()


def append_log(
    kind: str,
    payload: dict[str, Any],
    version_id: Optional[str] = None,
    signature: Optional[str] = None,
) -> str:
    """Append an entry to the append-only log. Returns the entry hash.

    Each entry is hashed with egca/log/v1 and chained to the previous entry.
    One writer at a time (PostgreSQL advisory transaction lock ensures serialisation).
    Inside batching(batch) the entry is buffered and written by flush_batch().
    """
    entry = _prepare_entry(kind, payload, version_id, signature)
    batch = _BATCH.get()
    if batch is not None:
        batch.entries.append(entry)
        return entry["entry_hash"]
    _write_entries([entry])
    return entry["entry_hash"]


def append_log_many(entries: list) -> list[str]:
    """Write several entries in ONE transaction, in order, chain preserved.
    entries: prepared entries (from a LogBatch) or (kind, payload[, version_id[, signature]])."""
    prepared = []
    for e in entries:
        if isinstance(e, dict) and "entry_hash" in e:
            prepared.append(e)
        else:
            kind, payload, *rest = e
            prepared.append(_prepare_entry(kind, payload, *(list(rest) + [None, None])[:2]))
    _write_entries(prepared)
    return [e["entry_hash"] for e in prepared]


def flush_batch(batch: "LogBatch | None") -> None:
    if batch is None or not batch.entries:
        return
    entries, batch.entries = batch.entries, []
    append_log_many(entries)


def get_log_chain(limit: int = 100) -> list[dict[str, Any]]:
    """Return the most recent log entries, newest first."""
    import json

    with db.pool().connection() as conn:
        with conn.cursor() as cur:
            _ensure_log_table(conn)
            cur.execute(
                """
                SELECT entry_hash, prev_hash, kind, version_id, payload_json, created_at, signature
                FROM append_only_log
                ORDER BY id DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return [
        {
            "entry_hash": r[0],
            "prev_hash": r[1],
            "kind": r[2],
            "version_id": r[3],
            "payload": json.loads(r[4]),
            "created_at": r[5].isoformat() if r[5] else None,
            "signature": r[6],
        }
        for r in rows
    ]


def verify_chain() -> bool:
    """Verify the log chain is intact: each entry's hash recomputes and chains to prev."""
    import json

    with db.pool().connection() as conn:
        with conn.cursor() as cur:
            _ensure_log_table(conn)
            cur.execute(
                "SELECT entry_hash, prev_hash FROM append_only_log ORDER BY id ASC"
            )
            rows = cur.fetchall()
    prev = "0" * 64
    for entry_hash, prev_hash_db in rows:
        if prev_hash_db != prev:
            return False
        # payload_json IS the serialized entry_payload that was hashed in append_log
        with db.pool().connection() as conn2:
            with conn2.cursor() as cur2:
                cur2.execute(
                    "SELECT payload_json FROM append_only_log WHERE entry_hash = %s",
                    (entry_hash,),
                )
                row = cur2.fetchone()
        entry = json.loads(row[0])
        expected = log_hash(entry)
        if expected != entry_hash:
            return False
        prev = entry_hash
    return True
