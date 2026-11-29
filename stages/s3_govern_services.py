from __future__ import annotations

import json
import urllib.request
from abc import ABC, abstractmethod

from app.circuit_breaker import CircuitBreaker


class VersionCheckService(ABC):
    @abstractmethod
    def is_latest_version(self, sha256: str, version_seq: int) -> bool:
        ...


class JobOpenCheckService(ABC):
    @abstractmethod
    def is_job_open(self, upload_id: str) -> tuple[bool, str]:
        ...


class NearDuplicateService(ABC):
    @abstractmethod
    def is_near_duplicate(self, sha256: str, clean_artifact_sha256: str) -> tuple[bool, str]:
        ...


class HttpVersionCheckService(VersionCheckService):
    def __init__(self, base_url: str, timeout: int = 5, breaker: CircuitBreaker | None = None):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._breaker = breaker or CircuitBreaker()

    def is_latest_version(self, sha256: str, version_seq: int) -> bool:
        if self._breaker.is_open:
            return True
        try:
            url = f"{self._base_url}/version/latest?sha256={sha256}&version_seq={version_seq}"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode())
            self._breaker.record_success()
            return bool(data.get("is_latest", True))
        except Exception:
            self._breaker.record_failure()
            return True


class HttpJobOpenCheckService(JobOpenCheckService):
    def __init__(self, base_url: str, timeout: int = 5, breaker: CircuitBreaker | None = None):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._breaker = breaker or CircuitBreaker()

    def is_job_open(self, upload_id: str) -> tuple[bool, str]:
        if self._breaker.is_open:
            return (True, "circuit_open_fail_open")
        try:
            url = f"{self._base_url}/job/status?upload_id={upload_id}"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode())
            self._breaker.record_success()
            return (bool(data.get("is_open", True)), str(data.get("reason", "")))
        except Exception:
            self._breaker.record_failure()
            return (True, "circuit_fail_open")


class HttpNearDuplicateService(NearDuplicateService):
    def __init__(self, base_url: str, timeout: int = 5, breaker: CircuitBreaker | None = None):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._breaker = breaker or CircuitBreaker()

    def is_near_duplicate(self, sha256: str, clean_artifact_sha256: str) -> tuple[bool, str]:
        if self._breaker.is_open:
            return (False, "circuit_open_fail_open")
        try:
            url = f"{self._base_url}/near-duplicate"
            payload = json.dumps({"sha256": sha256, "clean_artifact_sha256": clean_artifact_sha256}).encode()
            req = urllib.request.Request(url, data=payload, method="POST")
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode())
            self._breaker.record_success()
            return (bool(data.get("is_duplicate", False)), str(data.get("reason", "")))
        except Exception:
            self._breaker.record_failure()
            return (False, "circuit_fail_open")


class NullVersionCheckService(VersionCheckService):
    def is_latest_version(self, sha256: str, version_seq: int) -> bool:
        return True


class NullJobOpenCheckService(JobOpenCheckService):
    def is_job_open(self, upload_id: str) -> tuple[bool, str]:
        return (True, "")


class NullNearDuplicateService(NearDuplicateService):
    def is_near_duplicate(self, sha256: str, clean_artifact_sha256: str) -> tuple[bool, str]:
        return (False, "")


def get_version_service(cfg) -> VersionCheckService:
    if cfg.version_service_enabled and cfg.version_service_url:
        return HttpVersionCheckService(cfg.version_service_url, cfg.version_service_timeout)
    return NullVersionCheckService()


def get_job_service(cfg) -> JobOpenCheckService:
    if cfg.job_service_enabled and cfg.job_service_url:
        return HttpJobOpenCheckService(cfg.job_service_url, cfg.job_service_timeout)
    return NullJobOpenCheckService()


def get_near_dup_service(cfg) -> NearDuplicateService:
    if cfg.near_dup_service_enabled and cfg.near_dup_service_url:
        return HttpNearDuplicateService(cfg.near_dup_service_url, cfg.near_dup_service_timeout)
    return NullNearDuplicateService()