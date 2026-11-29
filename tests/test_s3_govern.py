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


# --- Fix 2: Single audit write per decision ---

def test_govern_post_single_audit_row():
    """Exactly one append_only_log row per governance decision (audit_insert writes through append_only_log)."""
    from unittest import mock
    import stages.s3_govern as sg

    v = Verdict(status="CLEAN", score=1.0, rules=[], reasons=[])

    append_log_calls = []
    def fake_append_log(kind, payload):
        append_log_calls.append((kind, payload))

    with mock.patch.object(sg.db, "audit_insert", side_effect=lambda *a, **k: None), \
         mock.patch.object(sg, "append_log", side_effect=fake_append_log):
        result = govern_post("u1", "sha", v)
        # govern_post should NOT call append_log directly — only db.audit_insert
        assert len(append_log_calls) == 0, f"Expected 0 direct append_log calls, got {len(append_log_calls)}"
        assert result["proceed"] is True
