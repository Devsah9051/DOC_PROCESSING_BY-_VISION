from __future__ import annotations

from typing import List

import pymupdf

from app.config import config
from app.hash import block_hash, clean_hash
from app.schemas import PageReport, WordRecord, Flag
from stages.s2_verify.text_extractor import (
    _extract_text_words,
    _image_area_ratio,
)
from stages.s2_verify.rules_engine import cheap_rules, font_rules
from stages.s2_verify.render_engine import (
    render_page,
    make_text_erased,
    ghost_diff,
    contrast,
    _crop,
)
from stages.s2_verify.ocr import _scale
from stages.s2_verify.ocr_gate import run_ocr_gate, _audit_sample, MIN_TEXT_LAYER_WORDS, IMAGE_HEAVY_RATIO
from stages.s2_verify.injection_scanner import scan_injection_sources
from stages.s2_verify.verdict_engine import (
    classify_text_layer,
    compute_verdict,
    build_clean_text,
)

__all__ = ["verify_pages", "verify_pages_async"]


def _process_page(page, doc, cfg, flags, text_words, all_injection_texts, page_images, page_reports):
    """Process a single page: extract words, apply rules, render, ghost diff, contrast."""
    pno = page.number
    rect = page.rect
    try:
        words = _extract_text_words(page, pno, doc)
    except Exception:
        words = []
    has_text_layer = len(words) >= MIN_TEXT_LAYER_WORDS
    page_flags: List[Flag] = []

    try:
        img_ratio = _image_area_ratio(page)
    except Exception:
        img_ratio = 0.0
    if img_ratio > IMAGE_HEAVY_RATIO and len(words) < 5:
        ev = f"page {pno} image_ratio={img_ratio:.2f}"
        flags.append(("IMAGE_HEAVY_SCAN", ev, "low"))
        page_flags.append(Flag(rule_id="IMAGE_HEAVY_SCAN", evidence=ev, severity="low"))

    try:
        for w in words:
            for r in cheap_rules(w, rect, page):
                flags.append((r.rule_id, r.evidence, r.severity))
                w["flags"].append(r.rule_id)
                page_flags.append(Flag(rule_id=r.rule_id, evidence=r.evidence, severity=r.severity))
            for r in font_rules(w):
                flags.append((r.rule_id, r.evidence, r.severity))
                w["flags"].append(r.rule_id)
            text_words.append(w)
            all_injection_texts.append(w["text"])
    except Exception:
        pass

    orig = erased = None
    needs_ocr = False
    if words:
        try:
            orig = render_page(page, cfg.dpi)
            erased = make_text_erased(doc, pno, cfg.dpi).image
        except Exception:
            needs_ocr = True
            ev = f"page {pno} text erase failed"
            flags.append(("NEEDS_OCR", ev, "low"))
            page_flags.append(Flag(rule_id="NEEDS_OCR", evidence="erase failed", severity="low"))

    try:
        scale = _scale()
        margin = cfg.ocr_margin
        for w in words:
            try:
                bbox = tuple(w["bbox"])
                crop_o = _crop(orig, bbox, scale, margin) if orig is not None else None
                crop_e = _crop(erased, bbox, scale, margin) if erased is not None else None
                if crop_o is not None and crop_e is not None:
                    gd = ghost_diff(crop_o, crop_e)
                    w["visible"] = not gd.not_visible
                    w["ink"] = gd.ink
                    if gd.not_visible:
                        ev = f"word '{w['text']}' ink={gd.ink:.2f}"
                        flags.append(("NOT_VISIBLE", ev, "high"))
                        w["flags"].append("NOT_VISIBLE")
                        page_flags.append(Flag(rule_id="NOT_VISIBLE", evidence=ev, severity="high"))
                    else:
                        w["visible"] = True
                else:
                    w["visible"] = True
                if crop_e is not None:
                    cr = contrast(w.get("color", 0), crop_e)
                    w["contrast_ratio"] = cr.ratio
                    if cr.low_contrast:
                        ev = f"word '{w['text']}' ratio={cr.ratio:.2f}"
                        flags.append(("LOW_CONTRAST", ev, "low"))
                        w["flags"].append("LOW_CONTRAST")
                        page_flags.append(Flag(rule_id="LOW_CONTRAST", evidence=ev, severity="low"))
            except Exception:
                pass
    except Exception:
        pass

    page_images[pno] = (orig, erased, needs_ocr)
    page_reports.append(
        PageReport(
            page=pno,
            has_text_layer=has_text_layer,
            needs_ocr=needs_ocr,
            words=[
                WordRecord(
                    word_id=w["word_id"], page=w["page"], bbox=w["bbox"],
                    text=w["text"], source=w["source"], visible=w["visible"],
                    flags=list(w["flags"]), size=w.get("size"), bold=w.get("bold"),
                    color=w.get("color"), font=w.get("font"),
                )
                for w in words
            ],
            flags=page_flags,
            ocr_used=False,
        )
    )


def _build_block_records(matched):
    """Build block records with block hashes and clean_artifact_sha256."""
    block_records = []
    block_hashes = []
    for w in matched:
        bh = block_hash({
            "block_id": w.word_id, "page": w.page,
            "bbox": list(w.bbox),
            "verdict": w.classification or "UNCORROBORATED_NOT_VISIBLE",
        })
        block_hashes.append(bh)
        block_records.append({
            "block_id": w.word_id, "block_hash": bh, "page": w.page,
            "frame_id": None, "bbox": list(w.bbox), "column_id": None,
            "reading_order": 0,
            "verdict": w.classification or "UNCORROBORATED_NOT_VISIBLE",
        })
    clean_artifact_sha256 = clean_hash(block_hashes) if block_hashes else clean_hash([])
    return block_records, clean_artifact_sha256


def verify_pages(doc: pymupdf.Document, sha256: str, cfg=config):
    """Run Stage 2 over every page (synchronous).
    Returns (page_reports, flags, matched, ocr_only, clean_text, verdict,
             block_records, parse_status, clean_artifact_sha256)."""
    page_reports: List[PageReport] = []
    flags: List[tuple] = []
    text_words: List[dict] = []
    all_injection_texts: List[str] = []
    page_images = {}

    for page in doc:
        _process_page(page, doc, cfg, flags, text_words, all_injection_texts, page_images, page_reports)

    full_images = {}
    for pno, (orig, erased, needs_ocr) in page_images.items():
        page = doc[pno]
        if orig is None:
            orig = render_page(page, cfg.dpi)
        full_images[pno] = orig

    audit_sample = _audit_sample(sha256, len(doc))
    ocr_boxes, page_ocr_used = run_ocr_gate(
        doc, page_images, text_words, full_images, audit_sample, cfg, all_injection_texts
    )
    for pno, used in page_ocr_used.items():
        if used:
            page_reports[pno].ocr_used = True

    matched, ocr_only = classify_text_layer(text_words, ocr_boxes)
    for w in matched:
        if w.classification == "MISMATCH":
            flags.append(("MISMATCH", f"page {w.page} text/OCR mismatch", "medium"))
        elif w.classification == "TEXT_ONLY":
            flags.append(("TEXT_ONLY", f"page {w.page} text-layer word not found by OCR", "high"))

    strong, weak = scan_injection_sources(doc, all_injection_texts)
    if strong:
        flags.append(("INJECTION_STRONG", "strong injection pattern detected", "critical"))

    verdict = compute_verdict(flags, strong, weak, cfg.weights)
    clean_text = build_clean_text(matched, ocr_only)
    block_records, clean_artifact_sha256 = _build_block_records(matched)

    if verdict.status == "QUARANTINE":
        parse_status = "PARSE_FAILED"
    elif len(ocr_only) > 0:
        parse_status = "PARSED_WITH_WARNINGS"
    else:
        parse_status = "PARSED"

    return page_reports, flags, matched, ocr_only, clean_text, verdict, block_records, parse_status, clean_artifact_sha256


def _cpu_page_work(pno, words, orig, erased, cfg):
    """CPU-bound per-page work: ghost diff + contrast."""
    word_flags, word_visible, word_ink, word_contrast = [], [], [], []
    scale = _scale()
    margin = cfg.ocr_margin
    for w in words:
        vis, ink, cr = True, None, None
        try:
            bbox = tuple(w["bbox"])
            crop_o = _crop(orig, bbox, scale, margin) if orig is not None else None
            crop_e = _crop(erased, bbox, scale, margin) if erased is not None else None
            if crop_o is not None and crop_e is not None:
                gd = ghost_diff(crop_o, crop_e)
                vis = not gd.not_visible
                ink = gd.ink
                if gd.not_visible:
                    word_flags.append("NOT_VISIBLE")
            if crop_e is not None:
                c = contrast(w.get("color", 0), crop_e)
                cr = c.ratio
                if c.low_contrast:
                    word_flags.append("LOW_CONTRAST")
        except Exception:
            pass
        word_visible.append(vis)
        word_ink.append(ink)
        word_contrast.append(cr)
    return word_flags, word_visible, word_ink, word_contrast


def _ocr_page_work(orig, regions, pno, all_injection_texts):
    """OCR work for a single page."""
    from stages.s2_verify.ocr import ocr_region
    boxes = []
    for bbox_pts, _label in regions:
        for ob in ocr_region(orig, bbox_pts, pno):
            boxes.append(ob)
            all_injection_texts.append(ob.text)
    return boxes


async def verify_pages_async(doc, sha256, cfg=config, process_pool=None, thread_pool=None):
    """Async Stage 2: page-level concurrency with bounded semaphore."""
    import asyncio
    sem = asyncio.Semaphore(cfg.max_concurrent_pages)
    loop = asyncio.get_event_loop()
    page_reports: List[PageReport] = []
    flags: List[tuple] = []
    text_words: List[dict] = []
    all_injection_texts: List[str] = []
    page_images = {}

    for page in doc:
        _process_page(page, doc, cfg, flags, text_words, all_injection_texts, page_images, page_reports)

    full_images = {}
    for pno, (orig, erased, needs_ocr) in page_images.items():
        page = doc[pno]
        if orig is None:
            orig = render_page(page, cfg.dpi)
        full_images[pno] = orig

    audit_sample = _audit_sample(sha256, len(doc))

    async def _ocr_page(pno):
        async with sem:
            page = doc[pno]
            words = [w for w in text_words if w["page"] == pno]
            erased, needs_ocr = page_images[pno][1], page_images[pno][2]
            from stages.s2_verify.ocr_gate import _determine_regions
            regions = _determine_regions(page, words, full_images[pno], erased, needs_ocr, audit_sample, cfg)
            if not regions:
                return pno, []
            if thread_pool is not None:
                return pno, await loop.run_in_executor(thread_pool, _ocr_page_work, full_images[pno], regions, pno, all_injection_texts)
            return pno, _ocr_page_work(full_images[pno], regions, pno, all_injection_texts)

    ocr_results = await asyncio.gather(*[_ocr_page(pno) for pno in range(len(doc))])
    ocr_boxes: List = []
    page_ocr_used: dict = {}
    for pno, boxes in ocr_results:
        ocr_boxes.extend(boxes)
        page_ocr_used[pno] = len(boxes) > 0
        if page_ocr_used[pno]:
            page_reports[pno].ocr_used = True

    matched, ocr_only = classify_text_layer(text_words, ocr_boxes)
    for w in matched:
        if w.classification == "MISMATCH":
            flags.append(("MISMATCH", f"page {w.page} text/OCR mismatch", "medium"))
        elif w.classification == "TEXT_ONLY":
            flags.append(("TEXT_ONLY", f"page {w.page} text-layer word not found by OCR", "high"))

    strong, weak = scan_injection_sources(doc, all_injection_texts)
    if strong:
        flags.append(("INJECTION_STRONG", "strong injection pattern detected", "critical"))

    verdict = compute_verdict(flags, strong, weak, cfg.weights)
    clean_text = build_clean_text(matched, ocr_only)
    block_records, clean_artifact_sha256 = _build_block_records(matched)

    if verdict.status == "QUARANTINE":
        parse_status = "PARSE_FAILED"
    elif len(ocr_only) > 0:
        parse_status = "PARSED_WITH_WARNINGS"
    else:
        parse_status = "PARSED"

    return page_reports, flags, matched, ocr_only, clean_text, verdict, block_records, parse_status, clean_artifact_sha256