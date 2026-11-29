from __future__ import annotations

from app.schemas import Verdict
from stages.s3_govern import govern_pre, govern_post


def test_govern_pre_clean_proceeds():
    cfg = type("Config", (), {
        "pipeline_version": "1.0.0", "rules_version": "1.0.0",
        "weights": {}, "scan_enabled": False,
        "version_service_enabled": False, "version_service_url": "", "version_service_timeout": 5,
        "job_service_enabled": False, "job_service_url": "", "job_service_timeout": 5,
        "near_dup_service_enabled": False, "near_dup_service_url": "", "near_dup_service_timeout": 5,
        "circuit_failure_threshold": 3, "circuit_open_seconds": 60,
    })()
    result = govern_pre("u1", "sha", cfg)
    assert result["proceed"] is True


def test_govern_post_clean_proceeds():
    v = Verdict(status="CLEAN", score=1.0, rules=[], reasons=[])
    result = govern_post("u1", "sha", v)
    assert result["proceed"] is True


def test_govern_post_quarantine_stops():
    v = Verdict(status="QUARANTINE", score=10.0, rules=["INJECTION_STRONG"], reasons=["inj"])
    result = govern_post("u1", "sha", v)
    assert result["proceed"] is False
    assert "quarantined" in result["reason"]
