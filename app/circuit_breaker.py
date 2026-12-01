from __future__ import annotations

import threading
import time
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


class CircuitBreaker:
    """Thread-safe circuit breaker: N failures -> open for M seconds -> fail-open."""

    def __init__(self, failure_threshold: int = 3, open_seconds: int = 30, name: str = ""):
        self._failure_threshold = failure_threshold
        self._open_seconds = open_seconds
        self._name = name or "circuit"
        self._failures = 0
        self._opened_at: Optional[float] = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            if time.monotonic() - self._opened_at >= self._open_seconds:
                self._opened_at = None
                self._failures = 0
                return False
            return True

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._opened_at = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def call(self, fn: Callable[..., T], *args, fallback: T = None, **kwargs) -> T:
        """Execute fn with circuit protection. Returns fallback if open or fn raises."""
        if self.is_open:
            return fallback
        try:
            result = fn(*args, **kwargs)
            self.record_success()
            return result
        except Exception:
            self.record_failure()
            return fallback

    def status(self) -> dict:
        with self._lock:
            state = "closed"
            if self._opened_at is not None:
                if time.monotonic() - self._opened_at >= self._open_seconds:
                    self._opened_at = None
                    self._failures = 0
                else:
                    state = "open"
            return {
                "name": self._name,
                "state": state,
                "failures": self._failures,
                "threshold": self._failure_threshold,
                "open_seconds": self._open_seconds,
            }


def _ocr_breaker_settings() -> tuple[int, int]:
    """ADR-048: config.ocr_circuit_failure_threshold / ocr_circuit_open_seconds
    were documented but the breaker hard-coded 3 / 30."""
    try:
        from app.config import config
        return (max(1, int(config.ocr_circuit_failure_threshold)), max(1, int(config.ocr_circuit_open_seconds)))
    except Exception:
        return 3, 30


_ocr_breaker = CircuitBreaker(failure_threshold=_ocr_breaker_settings()[0], open_seconds=_ocr_breaker_settings()[1],
                              name="ocr")
_render_breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, name="render")
_db_breaker = CircuitBreaker(failure_threshold=5, open_seconds=30, name="db")
_version_breaker = CircuitBreaker(failure_threshold=3, open_seconds=60, name="version_check")
_job_breaker = CircuitBreaker(failure_threshold=3, open_seconds=60, name="job_check")


def get_ocr_breaker() -> CircuitBreaker:
    return _ocr_breaker


def get_render_breaker() -> CircuitBreaker:
    return _render_breaker


def get_db_breaker() -> CircuitBreaker:
    return _db_breaker


def get_version_breaker() -> CircuitBreaker:
    return _version_breaker


def get_job_breaker() -> CircuitBreaker:
    return _job_breaker


def all_breakers() -> list[CircuitBreaker]:
    return [_ocr_breaker, _render_breaker, _db_breaker, _version_breaker, _job_breaker]