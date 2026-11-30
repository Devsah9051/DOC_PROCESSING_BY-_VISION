"""Page previews for the result UI (ADR-047).

PNG renders of the processed document (max PREVIEW_MAX_PAGES pages, longest side
PREVIEW_MAX_PX), kept in memory on the Job and evicted with it; never persisted.
Coordinates in the result are PDF points of the processed document, so each
preview reports its page size in points for the overlay. Image uploads are
rendered from the same Stage 1 conversion the pipeline used (identical page
geometry). Uploads Stage 1 refused (REJECTED / BLOCKED) get no preview.
"""
from __future__ import annotations

from typing import List, Optional

PREVIEW_MAX_PAGES = 4
PREVIEW_MAX_PX = 1100


def render_previews(file_bytes: bytes, result: dict) -> Optional[List[dict]]:
    import pymupdf
    from app.config import config
    from stages.s1_image import image_to_pdf, sniff_image

    status = ((result or {}).get("verdict") or {})
    rules = set(status.get("rules") or [])
    if rules & {"REJECTED", "EXPIRED", "SCAN_INFECTED", "PIPELINE_ERROR"}:
        return None
    try:
        if sniff_image(file_bytes):
            file_bytes = image_to_pdf(file_bytes, config.max_pixels, config.max_pages).pdf_bytes
        if not file_bytes.startswith(b"%PDF-"):
            return None
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return None
    out = []
    try:
        for page in list(doc)[:PREVIEW_MAX_PAGES]:
            if page.rotation:
                page.set_rotation(0)      # result coordinates are unrotated (ADR-046)
            r = page.rect
            zoom = min(2.0, PREVIEW_MAX_PX / max(r.width, r.height))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            out.append({"page": page.number, "width_pt": round(r.width, 2), "height_pt": round(r.height, 2),
                        "png": pix.tobytes("png")})
    finally:
        doc.close()
    return out
