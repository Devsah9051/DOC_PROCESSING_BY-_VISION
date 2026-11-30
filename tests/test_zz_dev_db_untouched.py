"""Runs last (file order): the dev database from .env saw no writes during the
test session (ADR-041 Phase 0.1). Skipped when no dev DB is configured/reachable."""
from __future__ import annotations

import os

import pytest


def test_load_env_file_is_noop_under_pytest(monkeypatch):
    from app import db
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db._load_env_file()
    assert "DATABASE_URL" not in os.environ


def test_guard_rejects_non_test_database(monkeypatch):
    from tests.pg_guard import test_database_url
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u:p@localhost:5433/egca")
    with pytest.raises(pytest.fail.Exception):
        test_database_url()
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u:p@localhost:5433/egca_test")
    assert test_database_url().endswith("/egca_test")
    monkeypatch.delenv("TEST_DATABASE_URL")
    with pytest.raises(pytest.skip.Exception):
        test_database_url()


def test_dev_database_untouched_by_test_session():
    import conftest
    from tests.dev_db_snapshot import snapshot
    snap = conftest._DEV_DB_SNAPSHOT
    if not snap.get("before"):
        pytest.skip("no reachable dev database configured in .env")
    after = snapshot(snap["url"])
    assert after is not None
    assert after["counts"] == snap["before"]["counts"]
    assert after["stats"] == snap["before"]["stats"]
