"""ADR-039 P1: OCR timeout, audit sampling, shared sync/async OCR path."""
from __future__ import annotations

import time
import numpy as np

from app.config import config
import stages.s2_verify.ocr_service as osvc
from stages.s2_verify.ocr_gate import _audit_sample, ocr_page_boxes


def test_ocr_timeout_returns_on_time(monkeypatch):
    svc = osvc.get_ocr_service()
    monkeypatch.setattr(config, "ocr_timeout", 0.5)
    monkeypatch.setattr(osvc.OCRService, "_get_model", lambda self: object())
    monkeypatch.setattr(osvc, "invoke_ocr", lambda m, img: time.sleep(3) or [])
    monkeypatch.setattr(osvc.OCRService, "_check_circuit", lambda self: True)
    t0 = time.perf_counter()
    boxes, failed = ocr_page_boxes(svc, np.zeros((10, 10, 3), np.uint8), [([0, 0, 1, 1], "x")], 0)
    assert failed and boxes == []
    assert time.perf_counter() - t0 < 1.0


def test_audit_sampling_flag_on_unchanged(monkeypatch):
    monkeypatch.setattr(config, "ocr_audit_min_one_page", True)
    assert all(len(_audit_sample(f"sha{i}", 3)) >= 1 for i in range(50))


def test_audit_sampling_per_document(monkeypatch):
    monkeypatch.setattr(config, "ocr_audit_min_one_page", False)
    hits = [len(_audit_sample(f"sha-{i}", 4)) for i in range(1000)]
    frac = sum(1 for h in hits if h) / 1000
    assert abs(frac - config.audit_rate) < 0.025
    assert hits == [len(_audit_sample(f"sha-{i}", 4)) for i in range(1000)]  # deterministic
    assert max(hits) <= 1


def test_health_reports_ocr_environment():
    env = osvc.get_ocr_service().health_check()["environment"]
    assert {"paddleocr", "paddle", "supported_pair", "onednn_workaround"} <= set(env)
