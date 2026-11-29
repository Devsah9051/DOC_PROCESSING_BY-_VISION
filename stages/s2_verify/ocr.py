from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import cv2
import numpy as np
import pymupdf
from rapidfuzz import fuzz

from app.config import config
from app.db import pool  # noqa: F401  (ensures db importable; pool used by app)


class OcrUnavailable(Exception):
    """Raised when OCR cannot be performed (engine missing, model load failure, etc.)."""


@dataclass
class OcrBox:
    page: int
    bbox: List[float]  # page coords [x0,y0,x1,y1]
    text: str
    confidence: float


_ocr_singleton = None


def _get_ocr():
    global _ocr_singleton
    if _ocr_singleton is None:
        from paddleocr import PaddleOCR
        _ocr_singleton = PaddleOCR(use_doc_ocr=False, use_doc_v2=False, lang="en", show_log=False)
    return _ocr_singleton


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


def ocr_image(image_rgb: np.ndarray) -> List[tuple]:
    """Run PaddleOCR on an RGB image. Returns list of (bbox_px, text, conf).

    Raises OcrUnavailable if the OCR engine cannot be initialised or fails.
    Never silently returns [] on engine error.
    """
    try:
        ocr = _get_ocr()
        res = ocr.predict(image_rgb)
    except Exception as e:
        raise OcrUnavailable(f"OCR engine unavailable: {e}")
    boxes: List[tuple] = []
    if not res:
        return boxes
    for r in res:
        boxes.extend(_parse_ocr_result(r))
    return boxes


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
