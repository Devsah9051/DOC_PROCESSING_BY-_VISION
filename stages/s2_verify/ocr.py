from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

import cv2
import numpy as np
import pymupdf
from rapidfuzz import fuzz

from app.config import config
from app.db import pool  # noqa: F401  (ensures db importable; pool used by app)

# PaddleX 3.x probes the model hosters over the network on every import unless
# told not to: slow start-up and a failure mode on air-gapped hosts (ADR-046).
# Models are loaded from the local cache (~/.paddlex/official_models).
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")


class OcrUnavailable(Exception):
    """Raised when OCR cannot be performed (engine missing, model load failure, etc.)."""


@dataclass
class OcrBox:
    page: int
    bbox: List[float]  # page coords [x0,y0,x1,y1]
    text: str
    confidence: float
    # ADR-047 typography estimated from the page image (OCR has no font data):
    # size in pt from the line height, bold from ink density / colour
    size: Optional[float] = None
    bold: Optional[bool] = None


_ocr_singleton = None


def _get_ocr():
    global _ocr_singleton
    if _ocr_singleton is None:
        _ocr_singleton = new_paddle_ocr()
    return _ocr_singleton


def _major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except Exception:
        return 0


def _needs_onednn_off() -> bool:
    """PaddleOCR 2.x models on Paddle >= 3 fail in oneDNN ("OneDnnContext does
    not have the input Filter" / fused_conv2d); Paddle 3 enables oneDNN for CPU
    inference by default, ignoring PaddleOCR 2.x's enable_mkldnn=False."""
    try:
        import paddle
        import paddleocr
        return _major(getattr(paddleocr, "__version__", "0")) < 3 and _major(paddle.__version__) >= 3
    except Exception:
        return False


def ocr_environment() -> dict:
    """PaddleOCR / Paddle pair (ADR-039 P1-5), reported in /health.

    Supported pairs: paddleocr 2.x + paddlepaddle 2.x, or paddleocr 3.x +
    paddlepaddle 3.x. Any other pair runs with the ADR-038 oneDNN-off
    workaround (slow CPU inference)."""
    info = {"paddleocr": None, "paddle": None, "supported_pair": False, "onednn_workaround": False}
    try:
        import paddleocr
        info["paddleocr"] = getattr(paddleocr, "__version__", None)
    except Exception:
        pass
    try:
        import paddle
        info["paddle"] = getattr(paddle, "__version__", None)
    except Exception:
        pass
    if info["paddleocr"] and info["paddle"]:
        info["supported_pair"] = _major(info["paddleocr"]) == _major(info["paddle"])
        info["onednn_workaround"] = _needs_onednn_off()
    return info


def new_paddle_ocr():
    """Construct PaddleOCR across 2.x / 3.x (3.x rejects show_log)."""
    from paddleocr import PaddleOCR

    def _build():
        if _paddleocr_major() >= 3:
            # 3.x (ADR-039 P1-5): lean det+rec pipeline - no document
            # orientation / unwarping / textline-orientation models.
            # Mobile PP-OCRv5 det + en rec, batched recognition: ~8 s/page on
            # CPU vs ~180 s with the default server models (ADR-039 P1-5).
            try:
                return PaddleOCR(
                    lang="en",
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=False,
                    text_detection_model_name="PP-OCRv5_mobile_det",
                    text_recognition_model_name="en_PP-OCRv5_mobile_rec",
                    text_recognition_batch_size=8,
                )
            except TypeError:
                return PaddleOCR(lang="en")
        try:
            return PaddleOCR(lang="en", show_log=False)
        except TypeError:
            return PaddleOCR(lang="en")

    if not _needs_onednn_off():
        return _build()
    # 2.x creates its predictors inside __init__: force oneDNN off only for the
    # duration of construction, then restore paddle.inference.Config.
    import paddle.inference as pinf
    orig_init = pinf.Config.__init__
    orig_enable = pinf.Config.enable_mkldnn

    def _init(self, *a, **k):
        orig_init(self, *a, **k)
        try:
            self.disable_mkldnn()
        except Exception:
            pass

    pinf.Config.__init__ = _init
    pinf.Config.enable_mkldnn = lambda self, *a, **k: None
    try:
        return _build()
    finally:
        pinf.Config.__init__ = orig_init
        pinf.Config.enable_mkldnn = orig_enable


def _paddleocr_major() -> int:
    try:
        import paddleocr
        return _major(getattr(paddleocr, "__version__", "0"))
    except Exception:
        return 0


def tiers_supported() -> bool:
    """W2/W3 need PaddleOCR 3.x TextDetection / TextRecognition (ADR-042)."""
    if _paddleocr_major() < 3:
        return False
    try:
        from paddleocr import TextDetection, TextRecognition  # noqa: F401
        return True
    except Exception:
        return False


def invoke_ocr(model, image_rgb):
    """2.x exposes .ocr(); 3.x exposes .predict() (its .ocr() is a deprecated alias)."""
    if hasattr(model, "predict") and (_paddleocr_major() >= 3 or not hasattr(model, "ocr")):
        return model.predict(image_rgb)
    return model.ocr(image_rgb)


def _scale() -> float:
    return config.dpi / 72.0


def _points_to_pixels(bbox_pts, scale):
    return [round(c * scale) for c in bbox_pts]


def _pixels_to_points(pixels, scale):
    return [p / scale for p in pixels]


def _parse_ocr_result(res) -> List[tuple]:
    """Return list of (bbox_px [x0,y0,x1,y1], text, conf) from a PaddleOCR result."""
    out = []
    try:
        boxes = res.boxes
        texts = res.texts
        scores = res.scores
    except Exception:
        return out
    if boxes is None:
        return out
    try:
        boxes = boxes.cpu().numpy() if hasattr(boxes, "cpu") else np.asarray(boxes)
    except Exception:
        boxes = np.asarray(boxes)
    texts = texts or []
    scores = scores or []
    n = min(len(boxes), len(texts), len(scores))
    for i in range(n):
        box = boxes[i]
        try:
            pts = np.asarray(box).reshape(-1, 2)
        except Exception:
            continue
        x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
        text = str(texts[i]) if i < len(texts) else ""
        conf = float(scores[i]) if i < len(scores) else 0.0
        out.append(([x0, y0, x1, y1], text, conf))
    return out


def _box_to_xyxy(box) -> Optional[List[float]]:
    try:
        arr = np.asarray(box, dtype=float)
    except Exception:
        return None
    if arr.size == 4 and arr.ndim == 1:  # already [x0, y0, x1, y1]
        x0, y0, x1, y1 = arr.tolist()
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
    try:
        pts = arr.reshape(-1, 2)
    except Exception:
        return None
    return [float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())]


def _parse_3x_mapping(r) -> List[tuple]:
    """3.x OCRResult (dict-like): rec_texts / rec_scores / rec_polys|rec_boxes|dt_polys."""
    try:
        texts = list(r.get("rec_texts") or [])
        scores = list(r.get("rec_scores") or [])
        polys = None
        for key in ("rec_polys", "rec_boxes", "dt_polys"):
            v = r.get(key)
            if v is not None and len(v):
                polys = list(v)
                break
    except Exception:
        return []
    if polys is None:
        return []
    out = []
    for i in range(min(len(texts), len(scores), len(polys))):
        xyxy = _box_to_xyxy(polys[i])
        if xyxy is not None:
            out.append((xyxy, str(texts[i]), float(scores[i])))
    return out


def parse_ocr_output(res) -> List[tuple]:
    """Version-agnostic PaddleOCR result parser.

    Handles 3.x result objects (.boxes/.texts/.scores, or dict-like
    rec_texts/rec_scores/rec_polys) and 2.x nested lists
    [[ [box, (text, conf)], ... ]] (one inner list per image, None if empty).
    Returns list of (bbox_px [x0,y0,x1,y1], text, conf).
    """
    out: List[tuple] = []
    if not res:
        return out
    seq = res if isinstance(res, (list, tuple)) else [res]
    for item in seq:
        if item is None:
            continue
        if hasattr(item, "boxes") and hasattr(item, "texts"):
            out.extend(_parse_ocr_result(item))
            continue
        if hasattr(item, "get") and not isinstance(item, (list, tuple)):
            out.extend(_parse_3x_mapping(item))
            continue
        # 2.x: list of [box, (text, conf)] for one image
        for entry in item:
            try:
                box, (text, conf) = entry[0], (entry[1][0], entry[1][1])
            except Exception:
                continue
            xyxy = _box_to_xyxy(box)
            if xyxy is not None:
                out.append((xyxy, str(text), float(conf)))
    return out


def ocr_image(image_rgb: np.ndarray) -> List[tuple]:
    """Run PaddleOCR on an RGB image. Returns list of (bbox_px, text, conf).

    Raises OcrUnavailable if the OCR engine cannot be initialised or fails.
    Never silently returns [] on engine error.
    """
    # ADR-046: through the shared OCRService (one model copy, its executor,
    # timeout and circuit breaker). The second-look path used a separate
    # module-level PaddleOCR instance with no timeout and no breaker.
    from stages.s2_verify.ocr_service import get_ocr_service
    svc = get_ocr_service()
    if hasattr(svc, "ocr_raw"):
        return svc.ocr_raw(image_rgb)
    try:  # a service without ocr_raw (test doubles): legacy direct call
        res = invoke_ocr(_get_ocr(), image_rgb)
    except Exception as e:
        raise OcrUnavailable(f"OCR engine unavailable: {e}")
    return parse_ocr_output(res)


def ocr_region(image_rgb: np.ndarray, region_pts: List[float], page: int) -> List[OcrBox]:
    """OCR a rectangular region (page pts). Map boxes back to page coords.

    Points are multiplied by scale to get pixels (not divided), clamped to the
    image bounds, and OCR boxes are mapped back with (bx + x0) / scale.
    """
    scale = _scale()
    x0, y0, x1, y1 = [c * scale for c in region_pts]
    h, w = image_rgb.shape[:2]
    x0i = max(0, min(int(round(x0)), w - 1))
    y0i = max(0, min(int(round(y0)), h - 1))
    x1i = max(x0i + 1, min(int(round(x1)), w))
    y1i = max(y0i + 1, min(int(round(y1)), h))
    crop = image_rgb[y0i:y1i, x0i:x1i]
    if crop.size == 0:
        return []
    out: List[OcrBox] = []
    for (bx0, by0, bx1, by1), text, conf in ocr_image(crop):
        px = [(bx0 + x0) / scale, (by0 + y0) / scale, (bx1 + x0) / scale, (by1 + y0) / scale]
        out.append(OcrBox(page=page, bbox=[round(v, 2) for v in px], text=text, confidence=round(conf, 3)))
    return out
