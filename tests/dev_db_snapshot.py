"""Dev-DB snapshot (ADR-041 Phase 0.1): prove the test run never writes to the
development database named in .env. Read-only: SELECTs on catalog/stat views."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent


def dev_database_url() -> Optional[str]:
    """DATABASE_URL from .env, parsed WITHOUT touching os.environ."""
    env = ROOT / ".env"
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DATABASE_URL="):
            return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def snapshot(url: str) -> Optional[dict]:
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=3) as c:
            c.execute("SELECT pg_stat_clear_snapshot()")
            rows = c.execute(
                "SELECT relname, n_live_tup, n_tup_ins, n_tup_upd, n_tup_del "
                "FROM pg_stat_user_tables WHERE schemaname = 'public' ORDER BY relname"
            ).fetchall()
            counts = {}
            for (name, *_rest) in rows:
                counts[name] = c.execute(f'SELECT count(*) FROM public."{name}"').fetchone()[0]
            return {"stats": {r[0]: r[2:] for r in rows}, "counts": counts}
    except Exception:
        return None
