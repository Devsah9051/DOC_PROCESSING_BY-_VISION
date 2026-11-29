from __future__ import annotations

from typing import List, Tuple

import pymupdf


def _word_id(page: int, bbox: Tuple[float, float, float, float], text: str, source: str) -> str:
    import hashlib

    s = f"{page}:{bbox[0]:.2f}:{bbox[1]:.2f}:{bbox[2]:.2f}:{bbox[3]:.2f}:{text}:{source}"
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def flags_append(w: dict, rule_id: str, evidence: str, severity: str):
    w["flags"].append(rule_id)


def _image_area_ratio(page: pymupdf.Page) -> float:
    rect = page.rect
    area = rect.get_area()
    if area <= 0:
        return 0.0
    img_area = 0.0
    for img in page.get_images(full=True):
        try:
            for r in page.get_image_rects(img[0]):
                img_area += r.get_area()
        except Exception:
            continue
    return min(1.0, img_area / area)


def _extract_text_words(page: pymupdf.Page, pno: int, doc) -> List[dict]:
    """3.1 Text layer: spans with colour, size, opacity, render type, layer."""
    words: List[dict] = []
    d = page.get_text("dict")
    ocgs = doc.get_ocgs() or []
    ocg_off = {o.id for o in ocgs if not o.is_on}
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span.get("text", "")
                if not text:
                    continue
                bbox = tuple(span["bbox"])
                font_name = span.get("font", "")
                bold = bool(span.get("flags", 0) & 16) or any(
                    k in font_name.lower() for k in ("bold", "black", "heavy")
                )
                w = {
                    "word_id": _word_id(pno, bbox, text, "text_layer"),
                    "page": pno,
                    "bbox": list(bbox),
                    "text": text,
                    "source": "text_layer",
                    "visible": True,
                    "flags": [],
                    "size": span.get("size", 0),
                    "bold": bold,
                    "color": span.get("color", 0),
                    "font": font_name,
                    "alpha": span.get("alpha", 1.0),
                    "hidden_layer": False,
                }
                if span.get("ocg") in ocg_off:
                    w["hidden_layer"] = True
                    w["flags"].append("HIDDEN_LAYER")
                    flags_append(w, "HIDDEN_LAYER", "text in hidden optional-content layer", "high")
                words.append(w)
    return words