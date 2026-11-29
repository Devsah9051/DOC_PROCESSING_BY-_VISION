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
    """3.1 Text layer: spans with colour, size, opacity, render type, layer.
    
    Emits ONE token PER WORD (split span text), not per span.
    Tokens include non-null size/bold/color/font.
    """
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
                size = round(span.get("size", 0), 1)
                bold = bool(span.get("flags", 0) & 16) or any(
                    k in font_name.lower() for k in ("bold", "black", "heavy")
                )
                color = span.get("color", 0)
                alpha = span.get("alpha", 1.0)
                
                # Split span text into words
                span_words = text.split()
                if not span_words:
                    continue
                    
                # Distribute bbox width across words proportionally
                x0, y0, x1, y1 = bbox
                span_width = x1 - x0
                word_width = span_width / len(span_words) if len(span_words) > 0 else 0
                
                for i, word_text in enumerate(span_words):
                    word_x0 = x0 + i * word_width
                    word_x1 = x0 + (i + 1) * word_width
                    word_bbox = (word_x0, y0, word_x1, y1)
                    
                    w = {
                        "word_id": _word_id(pno, word_bbox, word_text, "text_layer"),
                        "page": pno,
                        "bbox": list(word_bbox),
                        "text": word_text,
                        "source": "text_layer",
                        "visible": True,
                        "flags": [],
                        "size": size,
                        "bold": bold,
                        "color": color,
                        "font": font_name,
                        "alpha": alpha,
                        "hidden_layer": False,
                    }
                    if span.get("ocg") in ocg_off:
                        w["hidden_layer"] = True
                        w["flags"].append("HIDDEN_LAYER")
                        flags_append(w, "HIDDEN_LAYER", "text in hidden optional-content layer", "high")
                    words.append(w)
    return words