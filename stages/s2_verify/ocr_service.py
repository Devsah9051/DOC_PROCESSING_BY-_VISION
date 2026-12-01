from __future__ import annotations

import threading
from typing import List, Optional, Tuple

import numpy as np

from app.config import config
from app.circuit_breaker import CircuitBreaker, get_ocr_breaker
from stages.s2_verify.ocr import OcrBox, _scale, OcrUnavailable, parse_ocr_output, new_paddle_ocr, invoke_ocr, ocr_environment, tiers_supported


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
    _total_timeouts = 0
    # ADR-039 P1-6: ONE long-lived single-worker executor owned by the service.
    # A timed-out inference keeps running on it in the background (its result
    # is dropped); the caller returns immediately.
    _executor = None
    _executor_lock = threading.Lock()

    @classmethod
    def _get_executor(cls):
        if cls._executor is None:
            with cls._executor_lock:
                if cls._executor is None:
                    import concurrent.futures
                    cls._executor = concurrent.futures.ThreadPoolExecutor(
                        max_workers=1, thread_name_prefix="egca-ocr")
        return cls._executor

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    # ---- ADR-042 Phase B: W2 text detection + W3 targeted recognition ----
    _det_model = None
    _rec_model = None

    def warm_up(self) -> None:
        """Pre-load PaddleOCR models at startup (full pipeline + W2/W3 models)
        and run one tiny inference each: the first real call otherwise paid
        oneDNN kernel set-up inside its timeout (ADR-047: the first scanned
        resume of a run timed out, opened the circuit and the next ones got no
        OCR at all)."""
        model = self._get_model()
        dummy = np.full((64, 256, 3), 255, np.uint8)
        try:
            invoke_ocr(model, dummy)
        except Exception:
            pass
        if tiers_supported():
            try:
                self._get_det().predict(dummy)
                list(self._get_rec().predict([dummy[:32, :128]]))
            except Exception:
                pass

    def _get_det(self):
        if OCRService._det_model is None:
            with OCRService._model_lock:
                if OCRService._det_model is None:
                    from paddleocr import TextDetection
                    OCRService._det_model = TextDetection(model_name=config.ocr_det_model, **_cpu_args())
        return OCRService._det_model

    def _get_rec(self):
        if OCRService._rec_model is None:
            with OCRService._model_lock:
                if OCRService._rec_model is None:
                    from paddleocr import TextRecognition
                    OCRService._rec_model = TextRecognition(model_name=config.ocr_rec_model, **_cpu_args())
        return OCRService._rec_model

    def _run(self, fn, *args):
        """Run one inference on the service's single worker with the OCR
        timeout + circuit breaker (same policy as batch_ocr_page)."""
        import concurrent.futures
        if not self._check_circuit():
            raise OcrUnavailable("OCR circuit open")
        OCRService._total_calls += 1
        future = self._get_executor().submit(fn, *args)
        timeout = ocr_timeout_for(args[0] if args else None)
        try:
            res = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            OCRService._total_timeouts += 1
            self._record_failure()
            raise OcrUnavailable(f"OCR timeout after {timeout:.0f}s")
        except OcrUnavailable:
            raise
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR inference failed: {e}")
        self._record_success()
        return res

    def detect_text(self, image_rgb: np.ndarray) -> List[list]:
        """W2: text-detection boxes for a page image, in page points [x0,y0,x1,y1]."""
        try:
            det = self._get_det()
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR detection model load failed: {e}")
        res = self._run(lambda img: list(det.predict(img)), image_rgb)
        scale = _scale()
        boxes = []
        for r in res or []:
            polys = r.get("dt_polys") if hasattr(r, "get") else None
            for poly in (polys if polys is not None else []):
                pts = np.asarray(poly).reshape(-1, 2)
                boxes.append([round(float(pts[:, 0].min()) / scale, 2), round(float(pts[:, 1].min()) / scale, 2),
                              round(float(pts[:, 0].max()) / scale, 2), round(float(pts[:, 1].max()) / scale, 2)])
        return boxes

    def recognize_crops(self, crops: List[np.ndarray]) -> List[Tuple[str, float]]:
        """W3: batched recognition of line crops -> [(text, score)] in input order."""
        if not crops:
            return []
        try:
            rec = self._get_rec()
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR recognition model load failed: {e}")
        # ADR-046: a batch is padded to its widest crop, so crops are recognised
        # in aspect-ratio order (similar widths per batch: ~25-30% faster on CPU)
        # and the results are put back in input order
        order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / max(1, crops[i].shape[0]))
        res = self._run(lambda cs: list(rec.predict(cs, batch_size=8)), [crops[i] for i in order])
        out: List[Tuple[str, float]] = [("", 0.0)] * len(crops)
        for k, r in enumerate(res or []):
            if k >= len(order):
                break
            get = r.get if hasattr(r, "get") else (lambda k, d=None: d)
            out[order[k]] = (str(get("rec_text", "") or ""), float(get("rec_score", 0.0) or 0.0))
        return out

    def _get_model(self):
        """Thread-safe lazy model load."""
        if OCRService._model is not None:
            return OCRService._model
        with OCRService._model_lock:
            if OCRService._model is None:
                OCRService._model = new_paddle_ocr()
                OCRService._ready = True
        return OCRService._model

    def _check_circuit(self) -> bool:
        # ADR-048: ocr_batch_enabled=false switches OCR off (documented for
        # "--no-ocr" runs, but read nowhere): every OCR call is then unavailable,
        # without counting as a failure
        if not getattr(config, "ocr_batch_enabled", True):
            return False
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

        # Model load is NOT part of the OCR time budget (warm_up() at startup;
        # a lazy first load happens here, outside the timeout).
        import concurrent.futures
        try:
            model = self._get_model()
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR model load failed: {e}")

        future = self._get_executor().submit(invoke_ocr, model, image_rgb)
        timeout = ocr_timeout_for(image_rgb)
        try:
            res = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()  # no-op if already running; its result is dropped
            OCRService._total_timeouts += 1
            self._record_failure()
            raise OcrUnavailable(f"OCR timeout after {timeout:.0f}s")
        except OcrUnavailable:
            raise
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR inference failed: {e}")

        raw_boxes: List[tuple] = parse_ocr_output(res)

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

    def ocr_raw(self, image_rgb: np.ndarray) -> list:
        """Full OCR of an image -> [(bbox_px, text, conf)] with the service's
        timeout and circuit breaker (second-look regions, ADR-046)."""
        import concurrent.futures
        if not self._check_circuit():
            raise OcrUnavailable("OCR circuit open")
        try:
            model = self._get_model()
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR model load failed: {e}")
        future = self._get_executor().submit(invoke_ocr, model, image_rgb)
        timeout = ocr_timeout_for(image_rgb)
        try:
            res = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            OCRService._total_timeouts += 1
            self._record_failure()
            raise OcrUnavailable(f"OCR timeout after {timeout:.0f}s")
        except Exception as e:
            self._record_failure()
            raise OcrUnavailable(f"OCR inference failed: {e}")
        self._record_success()
        return parse_ocr_output(res)

    def health_check(self) -> dict:
        return {
            "ready": OCRService._ready,
            "model_loaded": OCRService._model is not None,
            "circuit_state": "open" if OCRService._circuit.is_open else "closed",
            "circuit_failures": OCRService._circuit.status()["failures"],
            "total_calls": OCRService._total_calls,
            "total_failures": OCRService._total_failures,
            "total_timeouts": OCRService._total_timeouts,
            "environment": ocr_environment(),
        }


def ocr_timeout_for(image) -> float:
    """ADR-047: the OCR budget grows with the work. Full-page recognition cost
    is ~linear in image area; a fixed 30 s made large or dense scans time out on
    a busy CPU (and each timeout counts towards opening the circuit).
    config.ocr_timeout is the budget for a ~1.5 Mpx page, capped at 6x."""
    base = float(config.ocr_timeout)
    try:
        if isinstance(image, np.ndarray):
            mpx = image.shape[0] * image.shape[1] / 1e6
            return base * min(6.0, max(1.0, mpx / 1.5))
        if isinstance(image, (list, tuple)) and image and isinstance(image[0], np.ndarray):
            px = sum(c.shape[0] * c.shape[1] for c in image) / 1e6
            return base * min(6.0, max(1.0, px / 0.5))
    except Exception:
        pass
    return base


def _cpu_args() -> dict:
    """CPU inference threads = the machine's cores (PaddleOCR defaults to 10,
    oversubscribing smaller hosts). Override with config.ocr_cpu_threads."""
    import os
    try:
        n = int(getattr(config, "ocr_cpu_threads", 0) or 0) or (os.cpu_count() or 4)
    except Exception:
        n = 4
    return {"cpu_threads": max(1, min(n, 16))}


def get_ocr_service() -> OCRService:
    return OCRService()