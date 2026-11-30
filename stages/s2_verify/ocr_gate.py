from __future__ import annotations

from typing import List, Set, Tuple

import pymupdf

from app.config import config
from stages.s2_verify.ocr import ocr_region, OcrBox, OcrUnavailable
from stages.s2_verify.render_engine import render_page

MIN_TEXT_LAYER_WORDS = 3
IMAGE_HEAVY_RATIO = 0.5


def _audit_sample(sha256: str, page_count: int) -> Set[int]:
    """3.7(d) deterministic audit sample from sha256.

    ocr_audit_min_one_page=True (default, previous behaviour): page-level
    sampling with at least one audited page per document.
    ocr_audit_min_one_page=False (ADR-039 P1-7): the DOCUMENT is sampled by
    sha256 against audit_rate (so ~audit_rate of documents get one audited
    page). Pages that need OCR for other reasons are unaffected.
    """
    import hashlib

    sample: Set[int] = set()
    if page_count == 0:
        return sample
    digest = hashlib.sha256(sha256.encode("utf-8")).hexdigest()
    rate = config.audit_rate
    if not getattr(config, "ocr_audit_min_one_page", True):
        h = int(hashlib.sha256(f"{digest}:doc".encode("utf-8")).hexdigest(), 16)
        if (h % 1_000_000) < int(round(rate * 1_000_000)):
            sample.add((h // 1_000_000) % page_count)
        return sample
    n = max(1, int(round(page_count * rate)))
    for i in range(page_count):
        h = hashlib.sha256(f"{digest}:{i}".encode("utf-8")).hexdigest()
        if int(h, 16) % 100 < int(rate * 100):
            sample.add(i)
    while len(sample) < n and len(sample) < page_count:
        sample.add(len(sample) % page_count)
    return sample


def ocr_page_boxes(ocr_service, orig, regions, pno: int) -> Tuple[List[OcrBox], bool]:
    """ONE OCR call path for sync and async (ADR-039 P1-8): OCRService
    batch_ocr_page with its timeout + circuit breaker. Returns (boxes, failed)."""
    if not regions:
        return [], False
    if not ocr_service._check_circuit():
        return [], True  # circuit open: OCR not available for this page
    try:
        return ocr_service.batch_ocr_page(orig, regions, pno), False
    except OcrUnavailable:
        return [], True


def _determine_regions(
    page: pymupdf.Page,
    words: List[dict],
    orig,
    erased,
    needs_ocr: bool,
    audit_sample: Set[int],
    cfg,
) -> List[Tuple[list, str]]:
    """Determine OCR regions for a single page based on triggers."""
    from stages.s2_verify.rules_engine import cheap_rules, font_rules, EMPTY_SHAPE_CONTEXT

    pno = page.number
    has_text_layer = len(words) >= MIN_TEXT_LAYER_WORDS

    problem_words = []
    for w in words:
        # shape coverage is not an OCR trigger: skip get_drawings() here
        rflags = cheap_rules(w, page.rect, page, shape_ctx=EMPTY_SHAPE_CONTEXT) + font_rules(w)
        if any(
            r.rule_id in ("FONT_ANOMALY", "GARBLED", "INVISIBLE_OPACITY", "INVISIBLE_RENDER_MODE")
            for r in rflags
        ):
            problem_words.append(w)
        if w.get("visible") is False:
            problem_words.append(w)
        if w.get("contrast_ratio") is not None and w["contrast_ratio"] < cfg.contrast_min:
            problem_words.append(w)

    regions: List[Tuple[list, str]] = []
    if not has_text_layer:
        regions.append((list(page.rect), "full_page_no_text_layer"))
    elif needs_ocr:
        regions.append((list(page.rect), "full_page_erase_failed"))
    elif pno in audit_sample:
        regions.append((list(page.rect), "full_page_audit_sample"))
    elif problem_words:
        for w in problem_words:
            regions.append((list(w["bbox"]), f"flagged_word_{w['word_id']}"))
    else:
        from stages.s2_verify.text_extractor import _image_area_ratio

        if _image_area_ratio(page) > IMAGE_HEAVY_RATIO:
            for img in page.get_images(full=True):
                try:
                    for r in page.get_image_rects(img[0]):
                        regions.append((list(r), "image_region"))
                except Exception:
                    continue
    return regions


def region_scope(regions: List[Tuple[list, str]]):
    """None when OCR covers the full page, else the list of OCRed region bboxes."""
    if not regions or any(str(reason).startswith("full_page") for _, reason in regions):
        return None
    return [list(bbox) for bbox, _ in regions]


def run_ocr_gate(
    doc: pymupdf.Document,
    page_images: dict,
    text_words: List[dict],
    full_images: dict,
    audit_sample: Set[int],
    cfg,
    all_injection_texts: List[str],
    regions_out: dict | None = None,
    pages: Set[int] | None = None,
) -> Tuple[List[OcrBox], dict, Set[int]]:
    """3.7 OCR gate: determine regions, run batch OCR, return (ocr_boxes, page_ocr_used, ocr_failed_pages).

    regions_out (optional): filled with {page: [region_bbox, ...]} for pages
    OCRed only for specific regions (not a full-page trigger).
    """
    from stages.s2_verify.ocr_service import get_ocr_service

    ocr_service = get_ocr_service()
    ocr_boxes: List[OcrBox] = []
    page_ocr_used: dict = {}
    ocr_failed_pages: Set[int] = set()

    for pno in range(len(doc)):
        if pages is not None and pno not in pages:
            page_ocr_used[pno] = False  # handled by the W2/W3 tiers (ADR-042)
            continue
        page = doc[pno]
        words = [w for w in text_words if w["page"] == pno]
        orig = full_images[pno]
        erased, needs_ocr = page_images[pno][1], page_images[pno][2]

        regions = _determine_regions(page, words, orig, erased, needs_ocr, audit_sample, cfg)
        if regions_out is not None:
            scope = region_scope(regions)
            if scope is not None:
                regions_out[pno] = scope

        page_boxes, failed = ocr_page_boxes(ocr_service, orig, regions, pno)
        if failed:
            ocr_failed_pages.add(pno)
        for ob in page_boxes:
            ocr_boxes.append(ob)
            all_injection_texts.append(ob.text)
        page_ocr_used[pno] = len(page_boxes) > 0

    return ocr_boxes, page_ocr_used, ocr_failed_pages