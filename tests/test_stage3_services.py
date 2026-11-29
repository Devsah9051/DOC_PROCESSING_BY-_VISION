from __future__ import annotations

import pytest

from stages.s3_govern_services import (
    NullVersionCheckService, NullJobOpenCheckService, NullNearDuplicateService,
    HttpVersionCheckService, HttpJobOpenCheckService, HttpNearDuplicateService,
    CircuitBreaker, get_version_service, get_job_service, get_near_dup_service,
)

pytestmark = pytest.mark.no_stress


def test_null_version_service():
    assert NullVersionCheckService().is_latest_version("sha", 0) is True


def test_null_job_service():
    is_open, reason = NullJobOpenCheckService().is_job_open("u1")
    assert is_open is True


def test_null_near_dup_service():
    is_dup, _ = NullNearDuplicateService().is_near_duplicate("sha", "clean")
    assert is_dup is False


def test_http_version_fail_open():
    assert HttpVersionCheckService("http://localhost:9999", timeout=1).is_latest_version("sha", 0) is True


def test_http_job_fail_open():
    is_open, _ = HttpJobOpenCheckService("http://localhost:9999", timeout=1).is_job_open("u1")
    assert is_open is True


def test_http_near_dup_fail_open():
    is_dup, _ = HttpNearDuplicateService("http://localhost:9999", timeout=1).is_near_duplicate("sha", "c")
    assert is_dup is False


def test_factory_returns_null_when_disabled():
    class Cfg:
        version_service_enabled = False
        version_service_url = ""
        version_service_timeout = 5
        job_service_enabled = False
        job_service_url = ""
        job_service_timeout = 5
        near_dup_service_enabled = False
        near_dup_service_url = ""
        near_dup_service_timeout = 5
        circuit_failure_threshold = 3
        circuit_open_seconds = 60
    assert isinstance(get_version_service(Cfg()), NullVersionCheckService)
    assert isinstance(get_job_service(Cfg()), NullJobOpenCheckService)
    assert isinstance(get_near_dup_service(Cfg()), NullNearDuplicateService)