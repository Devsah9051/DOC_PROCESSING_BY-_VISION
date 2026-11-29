from __future__ import annotations

import threading
from typing import List, Optional, Tuple

import numpy as np

from app.config import config
from app.circuit_breaker import CircuitBreaker, get_ocr_breaker
from stages.s2_verify.ocr import OcrBox, _scale, _parse_ocr_result, OcrUnavailable


class OCRService:
    """Thread-safe OCR service with batch inference, circuit breaker, and health check."""

    _instance: Optional["OCRService"] = None
    _lock = threading.Lock()
    _model_lock = threading.Lock()
    _model = None
    _circuit = get_ocr_breaker()
    _ready = False
    _total_calls = 0
    _total_failures = 0

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def warm_up(self) -> None:
        """Pre-load PaddleOCR model at startup."""
        self._get_model()

    def _get_model(self):
        """Thread-safe lazy model load."""
        if OCRService._model is not None:
            return OCRService._model
        with OCRService._model_lock:
            if OCRService._model is None:
                from paddleocr import PaddleOCR
                OCRService._model = PaddleOCR(
                    use_doc_ocr=False, use_doc_v2=False, lang="en", show_log=False
                )
                OCRService._ready = True
        return OCRService._model

    def _check_circuit(self) -> bool:
        return not OCRService._circuit.is_open

    def _record_success(self) -> None:
        OCRService._circuit.record_success()

    def _record_failure(self) -> None:
        OCRService._circuit.record_failure()
        OCRService._total_failures += 1

    def batch_ocr_page(
        self, image_rgb: np.ndarray, regions: List[Tuple[list, str]], page: int
    ) -> List[OcrBox]:
        """Run ONE OCR inference on the full page. Raises OcrUnavailable on failure."""
        if not self._check_circuit():
            return []
        if not regions:
            return []

        OCRService._total_calls += 1
        scale = _scale()

        # Per-file time budget (configurable, default 30s)
        import concurrent.futures
        import threading

        def _run_ocr():
            model = self._get_model()
            return model.predict(image_rgb)

        try:
            # Run OCR with timeout
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(_run_ocr)
                res = future.result(timeout=config.ocr_timeout)
        except concurrent.futures.TimeoutError:
            self._record_failure()
            raise OcrUnavailable(f"OCR timeout after {config.ocr_timeout}s")
        except OcrUnavailable:
            raise
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR inference failed: {e}")

        raw_boxes: List[tuple] = []
        if res:
            for r in res:
                raw_boxes.extend(_parse_ocr_result(r))

        if not raw_boxes:
            self._record_success()
            return []

        ocr_boxes: List[OcrBox] = []
        for (bx0, by0, bx1, by1), text, conf in raw_boxes:
            px = [bx0 / scale, by0 / scale, bx1 / scale, by1 / scale]
            ocr_boxes.append(OcrBox(
                page=page, bbox=[round(v, 2) for v in px],
                text=text, confidence=round(conf, 3),
            ))

        self._record_success()
        return ocr_boxes

    def health_check(self) -> dict:
        return {
            "ready": OCRService._ready,
            "model_loaded": OCRService._model is not None,
            "circuit_state": "open" if OCRService._circuit.is_open else "closed",
            "circuit_failures": OCRService._circuit.status()["failures"],
            "total_calls": OCRService._total_calls,
            "total_failures": OCRService._total_failures,
        }


def get_ocr_service() -> OCRService:
    return OCRService()