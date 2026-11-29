from __future__ import annotations

import logging

import pytest

from app.observability import (
    get_correlation_id, set_correlation_id, setup_logging,
    record_stage, metrics_response,
)

pytestmark = pytest.mark.no_stress


def test_correlation_id_generated():
    cid = get_correlation_id()
    assert cid is not None
    assert len(cid) > 0


def test_correlation_id_settable():
    set_correlation_id("test-cid-123")
    assert get_correlation_id() == "test-cid-123"


def test_setup_logging_json():
    setup_logging()
    root = logging.getLogger()
    assert len(root.handlers) > 0


def test_record_stage_no_error():
    record_stage("stage1", "ok", 100.0)


def test_metrics_response():
    data, content_type = metrics_response()
    assert isinstance(data, bytes)