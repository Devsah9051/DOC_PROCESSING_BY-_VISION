from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.no_stress


def test_circuit_starts_closed():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=3, open_seconds=30, name="test")
    assert cb.is_open is False
    assert cb.status()["state"] == "closed"


def test_circuit_opens_after_threshold():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=3, open_seconds=30, name="test")
    for _ in range(3):
        cb.record_failure()
    assert cb.is_open is True


def test_circuit_recovers_after_open_seconds():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=2, open_seconds=1, name="test")
    for _ in range(2):
        cb.record_failure()
    assert cb.is_open is True
    time.sleep(1.1)
    assert cb.is_open is False


def test_circuit_success_resets_failures():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=3, open_seconds=30, name="test")
    cb.record_failure()
    cb.record_failure()
    cb.record_success()
    assert cb.status()["failures"] == 0


def test_circuit_call_fallback():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=1, open_seconds=30, name="test")
    cb.record_failure()
    result = cb.call(lambda: "should_not_run", fallback="fallback")
    assert result == "fallback"


def test_circuit_call_success():
    from app.circuit_breaker import CircuitBreaker
    cb = CircuitBreaker(failure_threshold=3, open_seconds=30, name="test")
    result = cb.call(lambda: "ok", fallback="fail")
    assert result == "ok"