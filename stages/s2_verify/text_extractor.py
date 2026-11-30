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


def _span_word_boxes(chars: list, span_bbox) -> List[Tuple[str, float, float]]:
    """Words of a span from its characters: (text, x0, x1). Whitespace splits
    words exactly like str.split(); x-range = union of the word's char boxes."""
    out: List[Tuple[str, float, float]] = []
    cur, x0, x1 = [], None, None
    for c in chars:
        ch = c.get("c", "")
        if not ch or ch.isspace():
            if cur:
                out.append(("".join(cur), x0, x1))
            cur, x0, x1 = [], None, None
            continue
        cb = c.get("bbox") or span_bbox
        cur.append(ch)
        x0 = cb[0] if x0 is None else min(x0, cb[0])
        x1 = cb[2] if x1 is None else max(x1, cb[2])
    if cur:
        out.append(("".join(cur), x0, x1))
    # guard: a zero-width glyph box would make a degenerate word box
    return [(t, a, b if b > a else a + 0.1) for t, a, b in out]


def _proportional_word_boxes(text: str, span_bbox) -> List[Tuple[str, float, float]]:
    """Fallback without char boxes: place words by character offset."""
    x0, _y0, x1, _y1 = span_bbox
    n = max(len(text), 1)
    per = (x1 - x0) / n
    out, i = [], 0
    for w in text.split():
        j = text.index(w, i)
        out.append((w, x0 + j * per, x0 + (j + len(w)) * per))
        i = j + len(w)
    return out


def _extract_text_words(page: pymupdf.Page, pno: int, doc) -> List[dict]:
    """3.1 Text layer: spans with colour, size, opacity, render type, layer.
    
    Emits ONE token PER WORD (split span text), not per span.
    Tokens include non-null size/bold/color/font.
    """
    words: List[dict] = []
    # rawdict = dict + per-character boxes ("chars" instead of "text")
    d = page.get_text("rawdict")
    ocgs = doc.get_ocgs() or []
    ocg_off = {o.id for o in ocgs if not o.is_on}
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                chars = span.get("chars") or []
                text = span.get("text") or "".join(c.get("c", "") for c in chars)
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
                
                # Split span text into words with their REAL horizontal extent
                # (ADR-045: the span width used to be divided equally among its
                # words, so every word box was approximate - a word after a run
                # of padding spaces was placed 50+ pt from where it is drawn,
                # and OCR matching / ghost-diff crops judged the wrong pixels).
                span_words = _span_word_boxes(chars, bbox) if chars else []
                if not span_words:
                    span_words = _proportional_word_boxes(text, bbox)
                if not span_words:
                    continue
                y0, y1 = bbox[1], bbox[3]

                for word_text, wx0, wx1 in span_words:
                    word_bbox = (wx0, y0, wx1, y1)
                    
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