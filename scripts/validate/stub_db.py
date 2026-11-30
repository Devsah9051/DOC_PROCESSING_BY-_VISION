"""Stub every DB touchpoint so evaluation scripts never write to any database."""
from __future__ import annotations


def stub_all_db() -> None:
    import app.db as db
    import app.log as log_mod
    import app.pipeline as pl
    import stages.s1_intake as s1
    import stages.s5_normalise as s5

    noop = lambda *a, **k: None  # noqa: E731
    for mod, names in ((db, ["cache_insert", "audit_insert", "scan_result_insert_full", "job_result_insert",
                             "register_version"]),
                       (s1, ["cache_insert", "scan_result_insert_full"]),
                       (pl, ["cache_insert", "audit_insert", "scan_result_insert_full"]),
                       (s5, ["cache_insert"])):
        for n in names:
            if hasattr(mod, n):
                setattr(mod, n, noop)
    for mod in (db, s1):
        mod.cache_get = lambda *a, **k: None
    s1.get_version = lambda *a, **k: None
    s1.get_version_by_sha256 = lambda *a, **k: None
    s1.register_version = lambda *a, **k: True
    log_mod._write_entries = lambda entries: None


def ensure_seal_key() -> None:
    """Ephemeral signing key for evaluation runs (outputs are never stored)."""
    import base64
    import os
    if os.environ.get("SEAL_KEY"):
        return
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    os.environ["SEAL_KEY"] = base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode()
