"""Test-database guard (ADR-041 Phase 0.1).

Postgres-backed tests may ONLY use TEST_DATABASE_URL:
  * unset            -> the test is skipped;
  * DB name not "*_test" -> the test FAILS HARD (never runs against a dev DB).
They never read DATABASE_URL or .env.
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

import pytest


def test_database_url() -> str:
    url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; skipping Postgres-backed test")
    name = urlparse(url).path.lstrip("/").split("?")[0]
    if not name.endswith("_test"):
        pytest.fail(f"refusing to run Postgres tests against database {name!r}: "
                    f"TEST_DATABASE_URL must point at a database whose name ends in '_test'",
                    pytrace=False)
    return url


test_database_url.__test__ = False  # not a test itself
