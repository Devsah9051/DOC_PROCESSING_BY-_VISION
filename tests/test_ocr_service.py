from __future__ import annotations

import numpy as np
import pytest

from stages.s2_verify.ocr import OcrBox
from stages.s2_verify.ocr_service import OCRService, get_ocr_service

pytestmark = pytest.mark.no_stress


def test_ocr_service_singleton():
    assert get_ocr_service() is get_ocr_service()


def test_ocr_service_health_check():
    health = get_ocr_service().health_check()
    assert "ready" in health
    assert "model_loaded" in health
    assert "circuit_state" in health


def test_ocr_service_batch_empty_regions():
    svc = get_ocr_service()
    img = np.full((50, 50, 3), 200, dtype=np.uint8)
    assert svc.batch_ocr_page(img, [], page=1) == []


def test_ocr_service_circuit_open():
    from app.circuit_breaker import get_ocr_breaker
    breaker = get_ocr_breaker()
    for _ in range(3):
        breaker.record_failure()
    img = np.full((50, 50, 3), 200, dtype=np.uint8)
    result = get_ocr_service().batch_ocr_page(img, [([0, 0, 10, 10], "t")], page=1)
    assert result == []
    breaker.reset()


def test_ocr_box_dataclass():
    ob = OcrBox(page=1, bbox=[0, 0, 100, 20], text="hello", confidence=0.99)
    assert ob.page == 1
    assert ob.text == "hello"