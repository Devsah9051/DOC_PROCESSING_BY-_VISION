"""Typography for OCR-only text (ADR-047).

A scanned / photographed resume has no fonts, so Stage 4 saw every OCR line with
size=None and bold=None and could find headings only by exact alias text. Here
each OCR line gets:

  * ``size``  - estimated font size in pt: the text-line box height (page pt)
    x 0.72 (PP-OCR boxes span ascender-to-descender, ~1.38 em);
  * ``bold``  - True when the line's strokes are clearly heavier than the
    page's typical line (ink coverage of the binarised crop >= 1.3 x the page
    median for lines of similar height), or when the line is drawn in a
    saturated colour while most lines are black/grey (coloured headings).

Pure numpy / OpenCV on the already-rendered page image.
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np

SIZE_FROM_BOX = 0.72
BOLD_INK_RATIO = 1.5
SIZE_SNAP = 0.20
COLOUR_SAT = 0.35


def _crop(img: np.ndarray, bbox, scale: float):
    h, w = img.shape[:2]
    x0 = max(0, int(bbox[0] * scale)); y0 = max(0, int(bbox[1] * scale))
    x1 = min(w, int(bbox[2] * scale)); y1 = min(h, int(bbox[3] * scale))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    return img[y0:y1, x0:x1]


def _stats(crop: np.ndarray):
    import cv2
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) if crop.ndim == 3 else crop
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ink = bw > 0
    cover = float(ink.mean())
    sat = 0.0
    if crop.ndim == 3 and ink.any():
        px = crop[ink].astype(np.float32) / 255.0
        mx, mn = px.max(axis=1), px.min(axis=1)
        sat = float(np.median((mx - mn) / np.maximum(mx, 1e-3)))
    return cover, sat


def annotate(ocr_boxes: List, images: Dict[int, np.ndarray], scale: float) -> None:
    """Measure each OCR line (height, ink coverage, ink saturation) and decide
    size / bold. Raw measurements stay on the box (``_h``, ``_cover``, ``_sat``)
    so ``decide`` can be re-run without the page image."""
    for ob in ocr_boxes:
        ob._h = float(ob.bbox[3] - ob.bbox[1])
        img = images.get(ob.page)
        crop = _crop(img, ob.bbox, scale) if img is not None else None
        ob._cover, ob._sat = _stats(crop) if crop is not None else (None, None)
    decide(ocr_boxes)


def decide(ocr_boxes: List) -> None:
    """size / bold from the stored measurements, per page.

    Sizes within +-SIZE_SNAP of the page's median line height are the body size:
    estimated sizes vary line to line, and a 0.5 pt difference made a grid of
    skill items a "larger" heading style (ADR-047)."""
    by_page: Dict[int, list] = {}
    for ob in ocr_boxes:
        if getattr(ob, "_h", None) is not None:
            by_page.setdefault(ob.page, []).append(ob)
    for boxes in by_page.values():
        hs = sorted(ob._h for ob in boxes)
        med_h = hs[len(hs) // 2] or 1.0
        rows = [ob for ob in boxes if getattr(ob, "_cover", None) is not None]
        covers = sorted(ob._cover for ob in rows)
        med_cover = (covers[len(covers) // 2] if covers else 0.0) or 1e-6
        coloured_share = (sum(1 for ob in rows if ob._sat >= COLOUR_SAT) / len(rows)) if rows else 0.0
        for ob in boxes:
            h = med_h if abs(ob._h - med_h) <= SIZE_SNAP * med_h else ob._h
            ob.size = round(max(1.0, h * SIZE_FROM_BOX), 1)
            if getattr(ob, "_cover", None) is None:
                ob.bold = None
                continue
            heavy = ob._cover >= BOLD_INK_RATIO * med_cover
            coloured = ob._sat >= COLOUR_SAT and coloured_share < 0.4
            ob.bold = bool(heavy or coloured)
