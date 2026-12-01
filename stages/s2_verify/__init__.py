from __future__ import annotations

from collections import defaultdict
from typing import List

import pymupdf

from app.config import config
from app.hash import block_hash, clean_hash
from app.schemas import PageReport, WordRecord, Flag, Verdict
from stages.s2_verify.raw_layer import raw_layer_flags
from stages.s2_verify.text_extractor import (
    _extract_text_words,
    _image_area_ratio,
)
from stages.s2_verify.rules_engine import (cheap_rules, font_rules, RULES, aggregate_flags, page_shape_context,
                                          strip_format_chars, homoglyph_words)
from stages.s2_verify.render_engine import (
    render_page,
    make_text_erased,
    ghost_diff,
    contrast,
    _crop,
)
from stages.s2_verify.ocr import _scale, OcrUnavailable
from stages.s2_verify.ocr_gate import run_ocr_gate, _audit_sample, MIN_TEXT_LAYER_WORDS, IMAGE_HEAVY_RATIO, region_scope
from stages.s2_verify.injection_scanner import scan_injection_sources
from stages.s2_verify.verdict_engine import (
    classify_text_layer,
    compute_verdict,
    build_clean_text,
    excluded_findings,
    VERIFIED,
    CORROBORATED_RENDER,
    OCR_ONLY,
    MISMATCH,
    TEXT_ONLY,
    NOT_VISIBLE,
)

__all__ = ["verify_pages", "verify_pages_async"]


def _mark_render_mode(page, words) -> None:
    """ADR-048: PDF text render mode per word from the text trace (3 = invisible,
    7 = clip only, never painted). INVISIBLE_RENDER_MODE could never fire: the
    render mode was read from span flags, which do not carry it."""
    try:
        spans = [(pymupdf.Rect(sp["bbox"]), int(sp.get("type", 0))) for sp in page.get_texttrace() or []]
    except Exception:
        return
    hidden = [r for r, t in spans if t in (3, 7)]
    if not hidden:
        return
    for w in words:
        b = w["bbox"]
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if any(r.x0 - 0.5 <= cx <= r.x1 + 0.5 and r.y0 - 0.5 <= cy <= r.y1 + 0.5 for r in hidden):
            w["render_mode"] = 3


OVERFLOW_BAND_PT = 45.0


def _alnum(t: str) -> str:
    return "".join(c for c in t.lower() if c.isalnum())


def _is_subsequence(small: str, big: str) -> bool:
    it = iter(big)
    return all(c in it for c in small)


def _page_lines(page) -> list:
    """[(y0, y1, [words])] text lines of a page, top to bottom."""
    out = []
    try:
        for b in page.get_text("dict").get("blocks", []):
            for ln in b.get("lines", []):
                t = "".join(sp.get("text", "") for sp in ln.get("spans", []))
                if t.strip():
                    out.append((ln["bbox"][1], ln["bbox"][3], t.split()))
    except Exception:
        return []
    return sorted(out)


def _line_groups(words) -> list:
    groups: list = []
    for w in sorted(words, key=lambda w: (round(w["bbox"][1]), w["bbox"][0])):
        if groups and abs(groups[-1][0]["bbox"][1] - w["bbox"][1]) <= 2.0:
            groups[-1].append(w)
        else:
            groups.append([w])
    return groups


def _repeats(line_words, other: str) -> bool:
    """The line's letters (spacing ignored: one copy is often glued, "fromrawmaterials")
    appear in the other page's band text."""
    from rapidfuzz import fuzz
    line = _alnum("".join(w["text"] for w in line_words))
    if len(line) < 8 or not other:
        return False
    return line in other or fuzz.partial_ratio(line, other) >= 90


def _drop_page_overflow(page, doc, words, flags, injection_texts=None):
    """ADR-046: print-to-PDF (wkhtmltopdf, browsers) clips the line that crosses
    a page break: the bottom of page N shows its top half, the top of page N+1
    its bottom half (or a full repeat). Both copies are only partly drawn, so the
    ghost diff (NOT_VISIBLE) and OCR (MISMATCH / TEXT_SOURCE) judged them hidden
    and clean public CVs were QUARANTINED.
      * glyph FRAGMENTS at the bottom whose letters are, in order, the next page's
        opening line -> dropped (the full text is on the next page);
      * a top-band line repeating a bottom-band line of the previous page ->
        dropped (duplicate);
      * a bottom-band line repeated at the top of the next page -> kept, marked
        overflow_dup (exempt from the visibility / OCR judgement).
    Repeating visible content gives an attacker nothing; dropped text is still
    injection-scanned."""
    if not words:
        return words
    h = page.rect.height
    drop: set = set()

    # bottom band vs next page
    if page.number + 1 < len(doc):
        band = [w for w in words if w["bbox"][1] >= h - OVERFLOW_BAND_PT]
        nxt_lines = _page_lines(doc[page.number + 1])[:2] if band else []
        if band and nxt_lines:
            window = _alnum(" ".join(t for _, _, ws in nxt_lines for t in ws))
            lens = sorted(len(w["text"]) for w in band)
            frag = _alnum("".join(w["text"] for w in sorted(band, key=lambda w: (round(w["bbox"][1]),
                                                                                    w["bbox"][0]))))
            if lens[len(lens) // 2] <= 3 and len(frag) >= 5 and _is_subsequence(frag, window):
                drop |= {id(w) for w in band}
            else:
                for grp in _line_groups(band):
                    if _repeats(grp, window):
                        for w in grp:
                            w["overflow_dup"] = True
    # top band vs previous page
    if page.number > 0:
        top = [w for w in words if w["bbox"][3] <= OVERFLOW_BAND_PT and id(w) not in drop]
        if top:
            ph = doc[page.number - 1].rect.height
            prev = _alnum(" ".join(t for y0, _, ws in _page_lines(doc[page.number - 1])
                                    if y0 >= ph - OVERFLOW_BAND_PT for t in ws))
            for grp in _line_groups(top):
                g_lens = sorted(len(w["text"]) for w in grp)
                frag = _alnum("".join(w["text"] for w in grp))
                if _repeats(grp, prev):
                    drop |= {id(w) for w in grp}
                # descender tails ("g", "p", "yp") of the line clipped at the top
                elif (prev and frag and g_lens[len(g_lens) // 2] <= 3 and len(frag) <= 12
                      and _is_subsequence(frag, prev)):
                    drop |= {id(w) for w in grp}
    if not drop:
        return words
    dropped = [w for w in words if id(w) in drop]
    if injection_texts is not None:
        injection_texts.append(" ".join(w["text"] for w in dropped))
    flags.append(("PAGE_OVERFLOW_CLIPPED", f"page {page.number}: {len(dropped)} words of a line clipped at the page "
                  "break and repeated on the neighbouring page", "informational", page.number))
    return [w for w in words if id(w) not in drop]


def _process_page(page, doc, cfg, flags, text_words, all_injection_texts, page_images, page_reports):
    """Process a single page: extract words, apply rules, render, ghost diff, contrast."""
    pno = page.number
    rect = page.rect
    try:
        words = _extract_text_words(page, pno, doc)
    except Exception as exc:
        # never silent (ADR-046): a page whose text layer cannot be read skips every
        # text-layer rule, so it must weigh on the verdict
        words = []
        flags.append(("TEXT_EXTRACTION_FAILED", f"page {pno}: {type(exc).__name__}", "medium", pno))
    words = _drop_page_overflow(page, doc, words, flags, all_injection_texts)
    _mark_render_mode(page, words)
    has_text_layer = len(words) >= MIN_TEXT_LAYER_WORDS
    page_flags: List[Flag] = []

    try:
        img_ratio = _image_area_ratio(page)
    except Exception:
        img_ratio = 0.0
    if img_ratio > IMAGE_HEAVY_RATIO and len(words) < 5:
        ev = f"page {pno} image_ratio={img_ratio:.2f}"
        flags.append(("IMAGE_HEAVY_SCAN", ev, "low", pno))
        page_flags.append(Flag(rule_id="IMAGE_HEAVY_SCAN", evidence=ev, severity="low"))

    # ADR-039 P0-4: drawings + text paint order fetched ONCE per page
    try:
        shape_ctx = page_shape_context(page) if words else None
    except Exception:
        shape_ctx = None
    for w in words:
        # per word: one failing word must not drop the rest of the page (ADR-046)
        try:
            for r in cheap_rules(w, rect, page, shape_ctx=shape_ctx):
                if r.rule_id == "COVERED_BY_SHAPE":
                    # decided after the render witness (ghost diff) below
                    w["_covered_ev"] = r.evidence
                    continue
                if r.rule_id == "ICON_GLYPH":
                    w["icon_glyph"] = True
                flags.append((r.rule_id, r.evidence, r.severity, pno))
                w["flags"].append(r.rule_id)
                page_flags.append(Flag(rule_id=r.rule_id, evidence=r.evidence, severity=r.severity))
            for r in font_rules(w):
                flags.append((r.rule_id, r.evidence, r.severity, pno))
                w["flags"].append(r.rule_id)
        except Exception as exc:
            flags.append(("TEXT_EXTRACTION_FAILED", f"page {pno} rule error: {type(exc).__name__}", "medium", pno))
        # ADR-046: zero-width / bidi / tag chars are evidence (flagged above), never
        # content - "Pyt\u200bhon" reaches clean_text, the injection scan and the
        # skill matcher as "Python"
        clean = strip_format_chars(w["text"])
        if clean != w["text"]:
            w["raw_text"] = w["text"]
            w["text"] = clean
        if not w["text"].strip():
            continue
        text_words.append(w)
        all_injection_texts.append(w["text"])

    for w in homoglyph_words(words):
        flags.append(("HOMOGLYPH_WORD", f"all-confusable non-Latin word on a Latin page: {w['text'][:20]!r}",
                      "medium", pno))
        w["flags"].append("HOMOGLYPH_WORD")

    orig = erased = None
    needs_ocr = False
    if words:
        try:
            orig = render_page(page, cfg.dpi)
            erased = make_text_erased(doc, pno, cfg.dpi).image
        except Exception:
            needs_ocr = True
            ev = f"page {pno} text erase failed"
            flags.append(("NEEDS_OCR", ev, "low", pno))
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
                    # ADR-041 A3: glyph-only words never produce NOT_VISIBLE.
                    # ADR-045: neither do punctuation-only words (":", ".", ","):
                    # thin glyphs give ~0 ghost-diff ink, OCR cannot read them
                    # alone to confirm, and they carry no hidden content. With
                    # exact word boxes 9 clean corpus CVs were quarantined by
                    # one colon or full stop. Recorded as evidence (weight 0).
                    punct_only = not any(ch.isalnum() for ch in str(w.get("text", "")))
                    if gd.not_visible and punct_only and not w.get("icon_glyph"):
                        flags.append(("NOT_VISIBLE_UNCONFIRMED",
                                      f"word '{w['text']}' ink={gd.ink:.2f} (punctuation-only thin glyph)",
                                      "informational", pno))
                    nv = (gd.not_visible and not w.get("icon_glyph") and not punct_only
                          and not w.get("overflow_dup"))
                    w["visible"] = not nv
                    w["ink"] = gd.ink
                    if nv:
                        # ADR-042 B3: a W1 candidate; it becomes a finding in
                        # _finalize_not_visible only if W3 cannot read the word
                        w["_nv_ev"] = f"word '{w['text']}' ink={gd.ink:.2f}"
                        w["flags"].append("NOT_VISIBLE")
                    else:
                        w["visible"] = True
                else:
                    w["visible"] = True
                if crop_e is not None:
                    cr = contrast(w.get("color", 0), crop_e)
                    w["contrast_ratio"] = cr.ratio
                    if cr.low_contrast:
                        ev = f"word '{w['text']}' ratio={cr.ratio:.2f}"
                        flags.append(("LOW_CONTRAST", ev, "low", pno))
                        w["flags"].append("LOW_CONTRAST")
                        page_flags.append(Flag(rule_id="LOW_CONTRAST", evidence=ev, severity="low"))
            except Exception:
                pass
    except Exception:
        pass

    # COVERED_BY_SHAPE is a finding only when the render witness agrees the
    # word is not visible; otherwise it is Informational evidence (weight 0).
    for w in words:
        ev = w.pop("_covered_ev", None)
        if ev is None:
            continue
        if w.get("visible") is False:
            rid, sev = "COVERED_BY_SHAPE", "medium"
        else:
            rid, sev = "COVERED_BY_SHAPE_INFO", "informational"
        flags.append((rid, ev, sev, pno))
        w["flags"].append(rid)
        page_flags.append(Flag(rule_id=rid, evidence=ev, severity=sev))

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


def _tiers_on(cfg) -> bool:
    from stages.s2_verify.ocr import tiers_supported
    return bool(getattr(cfg, "ocr_tiered_witness", False)) and tiers_supported()


def _w4_pages(page_images: dict, text_words: List[dict], n_pages: int, audit_sample, cfg) -> set:
    """W4 (full OCR): pages with no / too little text layer or a failed erase
    (+ the audit page while ocr_audit_min_one_page is on, one-release fallback)."""
    counts: dict = defaultdict(int)
    for w in text_words:
        if str(w.get("text", "")).strip():
            counts[w["page"]] += 1
    pages = {pno for pno, (_o, _e, needs) in page_images.items() if needs}
    pages |= {pno for pno in range(n_pages) if counts.get(pno, 0) < MIN_TEXT_LAYER_WORDS}
    if getattr(cfg, "ocr_audit_min_one_page", False):
        pages |= set(audit_sample)
    return pages


def _apply_tiers(tr, text_words, ocr_boxes, all_injection_texts, ocr_regions, page_ocr_used, failed_pages):
    ocr_boxes.extend(tr.ocr_boxes)
    all_injection_texts.extend(ob.text for ob in tr.ocr_boxes)
    ocr_regions.update(tr.regions)
    for pno in tr.used_pages:
        page_ocr_used[pno] = True
    failed_pages |= tr.failed_pages
    for w in text_words:
        if w["word_id"] in tr.confirmed_visible:
            w["visible"] = True  # W3 read it: the W1 "not visible" was a false positive


def _finalize_not_visible(text_words, flags, page_reports):
    """ADR-042 B3: NOT_VISIBLE is a finding only when no tier read the word;
    otherwise it stays as Informational evidence (NOT_VISIBLE_UNCONFIRMED)."""
    for w in text_words:
        ev = w.pop("_nv_ev", None)
        if ev is None:
            continue
        pno = w["page"]
        if w.get("visible") is False:
            rid, sev = "NOT_VISIBLE", "high"
        else:
            rid, sev, ev = "NOT_VISIBLE_UNCONFIRMED", "informational", ev + " (W3 read the word)"
            w["flags"] = ["NOT_VISIBLE_UNCONFIRMED" if f == "NOT_VISIBLE" else f for f in w.get("flags", [])]
        flags.append((rid, ev, sev, pno))
        if pno < len(page_reports):
            page_reports[pno].flags.append(Flag(rule_id=rid, evidence=ev, severity=sev))
            for wr in page_reports[pno].words:
                if wr.word_id == w["word_id"]:
                    wr.visible = bool(w.get("visible", True))
                    wr.flags = list(w.get("flags", []))


def _assign_columns(words: List) -> dict:
    """XY-cut column detection: assign column_id to each word based on x0 gaps."""
    if not words:
        return {}
    sorted_by_x = sorted(words, key=lambda w: w.bbox[0])
    column_breaks = []
    for i in range(1, len(sorted_by_x)):
        gap = sorted_by_x[i].bbox[0] - sorted_by_x[i - 1].bbox[0]
        if gap > 80:
            column_breaks.append((sorted_by_x[i - 1].bbox[0] + sorted_by_x[i].bbox[0]) / 2)
    word_columns = {}
    for w in words:
        x0 = w.bbox[0]
        col_id = sum(1 for bp in column_breaks if x0 > bp)
        word_columns[w.word_id] = col_id
    return word_columns


def _column_reading_order(words: List) -> List:
    """Sort words in column reading order: columns left-to-right, lines top-to-bottom within each column."""
    word_columns = _assign_columns(words)
    columns = defaultdict(list)
    for w in words:
        columns[word_columns.get(w.word_id, 0)].append(w)
    result = []
    reading_order = 0
    for col_id in sorted(columns.keys()):
        col_words = columns[col_id]
        col_words.sort(key=lambda w: (round(w.bbox[1]), round(w.bbox[0])))
        for w in col_words:
            w._column_id = col_id
            w._reading_order = reading_order
            reading_order += 1
            result.append(w)
    return result


def _build_block_records(matched):
    """Build block records with block hashes and clean_artifact_sha256.

    Uses column reading order (XY-cut), thousandths-integer coords for block_hash,
    and widened block_id including page + column + reading order.
    """
    ordered = _column_reading_order(list(matched))
    block_records = []
    block_hashes = []
    for w in ordered:
        # Round coords to thousandths (integers) for deterministic hashing
        bbox_ints = [round(c * 1000) for c in w.bbox]
        block_id = f"b{w.page}:{w.word_id}:{w._reading_order}"
        bh = block_hash({
            "block_id": block_id,
            "page": w.page,
            "bbox": bbox_ints,
            "verdict": w.classification or "UNCORROBORATED_NOT_VISIBLE",
        })
        block_hashes.append(bh)
        block_records.append({
            "block_id": block_id,
            "block_hash": bh,
            "page": w.page,
            "frame_id": None,
            "bbox": list(w.bbox),
            "column_id": getattr(w, "_column_id", 0),
            "reading_order": w._reading_order,
            "verdict": w.classification or "UNCORROBORATED_NOT_VISIBLE",
        })
    clean_artifact_sha256 = clean_hash(block_hashes) if block_hashes else clean_hash([])
    return block_records, clean_artifact_sha256



def _second_look_regions(matched, max_regions: int) -> dict:
    """Group TEXT_SOURCE words (no OCR line covered them) into tight line crops."""
    groups: dict = {}
    for w in matched:
        if w.classification != TEXT_ONLY or not w.visible:
            continue
        h = max(w.bbox[3] - w.bbox[1], 1.0)
        key = (w.page, round(((w.bbox[1] + w.bbox[3]) / 2) / h))
        g = groups.get(key)
        if g is None:
            groups[key] = [w.bbox[0], w.bbox[1], w.bbox[2], w.bbox[3], h]
        else:
            g[0], g[1] = min(g[0], w.bbox[0]), min(g[1], w.bbox[1])
            g[2], g[3] = max(g[2], w.bbox[2]), max(g[3], w.bbox[3])
    regions: dict = {}
    for (page, _), (x0, y0, x1, y1, h) in sorted(groups.items())[:max_regions]:
        regions.setdefault(page, []).append([x0 - 6.0, y0 - 0.3 * h, x1 + 6.0, y1 + 0.3 * h])
    return regions


def classify_with_second_look(text_words, ocr_boxes, full_images, ocr_available_pages, ocr_regions,
                              cfg, all_injection_texts):
    """classify_text_layer + (ADR-038) one second look: lines the full-page OCR
    missed are re-OCRed as tight crops, new non-duplicate boxes are added and
    the words re-classified. Pure image work (no pymupdf doc access)."""
    from stages.s2_verify import ocr as _ocr_mod
    from stages.s2_verify.verdict_engine import _iou

    matched, ocr_only = classify_text_layer(
        text_words, ocr_boxes, ocr_available_pages=ocr_available_pages, ocr_regions=ocr_regions,
    )
    if not getattr(cfg, "ocr_second_look_enabled", False):
        return matched, ocr_only
    regions = _second_look_regions(matched, int(getattr(cfg, "ocr_second_look_max_regions", 20)))
    if not regions:
        return matched, ocr_only
    new_boxes = []
    for page, rects in regions.items():
        img = full_images.get(page)
        if img is None:
            continue
        for rect in rects:
            try:
                found = _ocr_mod.ocr_region(img, rect, page)
            except _ocr_mod.OcrUnavailable:
                continue
            for ob in found:
                if any(o.page == ob.page and _iou(tuple(o.bbox), tuple(ob.bbox)) > 0.3 for o in list(ocr_boxes) + new_boxes):
                    continue  # duplicate of an existing line
                new_boxes.append(ob)
                all_injection_texts.append(ob.text)
    if not new_boxes:
        return matched, ocr_only
    return classify_text_layer(
        text_words, list(ocr_boxes) + new_boxes, ocr_available_pages=ocr_available_pages, ocr_regions=ocr_regions,
    )


def _ocr_typography(ocr_only, full_images) -> None:
    """ADR-047: estimated size / bold for OCR-only lines (scans have no fonts)."""
    try:
        from stages.s2_verify.ocr_typography import annotate
        annotate(ocr_only, full_images, _scale())
    except Exception:
        pass


def _unrotate(doc) -> None:
    """ADR-046: text boxes are in UNROTATED page space but a /Rotate page renders
    rotated, so every crop / ghost diff judged the wrong pixels (a clean
    /Rotate 90 page was QUARANTINED). Stage 2 works on its own in-memory copy of
    the document, so the rotation is dropped here; boxes and pixels then agree."""
    for page in doc:
        try:
            if page.rotation:
                page.set_rotation(0)
        except Exception:
            continue


def verify_pages(doc: pymupdf.Document, sha256: str, cfg=config):
    """Run Stage 2 over every page (synchronous).
    Returns (page_reports, flags, matched, ocr_only, clean_text, verdict,
             block_records, parse_status, clean_artifact_sha256)."""
    _unrotate(doc)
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
    ocr_regions: dict = {}
    tiered = _tiers_on(cfg)
    w4 = _w4_pages(page_images, text_words, len(doc), audit_sample, cfg) if tiered else None
    ocr_boxes, page_ocr_used, ocr_failed_pages_from_ocr_gate = run_ocr_gate(
        doc, page_images, text_words, full_images, audit_sample, cfg, all_injection_texts,
        regions_out=ocr_regions, pages=w4,
    )
    if tiered:
        from stages.s2_verify.witness_tiers import run_tiers
        from stages.s2_verify.ocr_service import get_ocr_service
        tr = run_tiers(text_words, full_images, set(range(len(doc))) - w4, sha256, cfg, get_ocr_service())
        _apply_tiers(tr, text_words, ocr_boxes, all_injection_texts, ocr_regions, page_ocr_used,
                     ocr_failed_pages_from_ocr_gate)
    _finalize_not_visible(text_words, flags, page_reports)
    for pno, used in page_ocr_used.items():
        if used:
            page_reports[pno].ocr_used = True

    # OCR failure only matters for pages that actually needed OCR
    # (erase failed). Audit-sample pages with good text layers don't need
    # OCR, so OCR failure there doesn't affect the tier.
    ocr_needed_pages = {pno for pno, (_, _, needs) in page_images.items() if needs}
    # ADR-046: a page that needed OCR is a failure only if OCR did NOT then run on
    # it (it used to be flagged NEEDS_OCR/high and forced to REVIEW even when the
    # OCR witness read it fine)
    ocr_failure_pages = {p for p in ocr_needed_pages
                         if not page_ocr_used.get(p) or p in set(ocr_failed_pages_from_ocr_gate)}
    for pno in ocr_failure_pages:
        flags.append(("NEEDS_OCR", f"page {pno} OCR unavailable or required", "high", pno))
        page_reports[pno].needs_ocr = True

    # Pages where OCR succeeded (not in ocr_unavailable_pages) can verify text-layer words.
    # ocr_failed_pages (from run_ocr_gate) + ocr_needed_pages (erase failed) are unavailable.
    ocr_unavailable_pages = set(ocr_failed_pages_from_ocr_gate) | ocr_failure_pages
    # ADR-041 A4: record every attempted-and-failed OCR call (Informational, weight 0)
    for pno in sorted(ocr_failed_pages_from_ocr_gate):
        flags.append(("OCR_UNAVAILABLE", f"page {pno} OCR attempted and failed", "informational", pno))
    # A page is OCR-available ONLY if OCR actually ran on it (ADR-038).
    ocr_available_pages = {pno for pno, used in page_ocr_used.items() if used} - ocr_unavailable_pages
    matched, ocr_only = classify_with_second_look(
        text_words, ocr_boxes, full_images, ocr_available_pages, ocr_regions, cfg, all_injection_texts,
    )
    _ocr_typography(ocr_only, full_images)
    for w in matched:
        if w.classification == MISMATCH:
            flags.append((MISMATCH, f"page {w.page} text/OCR mismatch", "medium", w.page))
        elif w.classification == TEXT_ONLY:
            flags.append((TEXT_ONLY, f"page {w.page} text-layer word not found by OCR", "high", w.page))

    # Add findings for words excluded from clean text (MISMATCH, TEXT_ONLY, NOT_VISIBLE)
    flags.extend(excluded_findings(matched))

    # ADR-046: text a naive parser reads but that is never painted (off-page,
    # clipped, hidden optional-content layer); its text also goes to the injection scan
    flags.extend(raw_layer_flags(doc, all_injection_texts))
    strong, weak = scan_injection_sources(doc, all_injection_texts)
    if strong:
        flags.append(("INJECTION_STRONG", "strong injection pattern detected", "high", None))

    # Aggregate per (rule, page) with caps before computing verdict
    flags = aggregate_flags(flags)
    verdict = compute_verdict(flags, strong, weak, cfg.weights)
    clean_text = build_clean_text(matched, ocr_only)
    block_records, clean_artifact_sha256 = _build_block_records(matched)

    # Parse status: QUARANTINE => PARSE_FAILED; OCR failure on needed page => PARTIAL
    if verdict.status == "QUARANTINE":
        parse_status = "PARSE_FAILED"
    elif ocr_failure_pages:
        parse_status = "PARTIAL"
        # Never CLEAN if OCR failed on a page that needed it
        if verdict.status == "CLEAN":
            verdict = Verdict(status="REVIEW", score=verdict.score,
                              rules=verdict.rules + ["OCR_FAILURE"],
                              reasons=verdict.reasons + ["OCR failed on page(s) requiring OCR"])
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
    """OCR work for a single page - same OCRService path as the sync gate
    (timeout + circuit breaker). Raises OcrUnavailable when OCR failed."""
    from stages.s2_verify.ocr_gate import ocr_page_boxes
    from stages.s2_verify.ocr_service import get_ocr_service
    boxes, failed = ocr_page_boxes(get_ocr_service(), orig, regions, pno)
    if failed:
        raise OcrUnavailable(f"page {pno} OCR unavailable")
    all_injection_texts.extend(ob.text for ob in boxes)
    return boxes


async def verify_pages_async(doc, sha256, cfg=config, process_pool=None, thread_pool=None):
    """Async Stage 2: page-level concurrency with bounded semaphore."""
    _unrotate(doc)
    import asyncio
    from stages.s2_verify.ocr import OcrUnavailable
    sem = asyncio.Semaphore(cfg.max_concurrent_pages)
    loop = asyncio.get_running_loop()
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

    from stages.s2_verify.ocr_gate import _determine_regions, ocr_page_boxes
    from stages.s2_verify.ocr_service import get_ocr_service
    ocr_service = get_ocr_service()

    # Regions are decided on the loop thread (pymupdf is not thread-safe);
    # only the OCRService call (same as sync: timeout + circuit) runs in the pool.
    ocr_regions: dict = {}
    page_regions: dict = {}
    tiered = _tiers_on(cfg)
    w4 = _w4_pages(page_images, text_words, len(doc), audit_sample, cfg) if tiered else None
    for pno in range(len(doc)):
        if w4 is not None and pno not in w4:
            page_regions[pno] = []  # handled by the W2/W3 tiers (ADR-042)
            continue
        page = doc[pno]
        words = [w for w in text_words if w["page"] == pno]
        erased, needs_ocr = page_images[pno][1], page_images[pno][2]
        regions = _determine_regions(page, words, full_images[pno], erased, needs_ocr, audit_sample, cfg)
        scope = region_scope(regions)
        if scope is not None:
            ocr_regions[pno] = scope
        page_regions[pno] = regions

    async def _ocr_page(pno):
        regions = page_regions[pno]
        if not regions:
            return pno, [], False
        async with sem:
            boxes, failed = await loop.run_in_executor(
                thread_pool, ocr_page_boxes, ocr_service, full_images[pno], regions, pno)
            return pno, boxes, failed

    ocr_results = await asyncio.gather(*[_ocr_page(pno) for pno in range(len(doc))])
    ocr_boxes: List = []
    page_ocr_used: dict = {}
    ocr_failed_pages_from_ocr_gate: set = set()
    ocr_needed_pages: set = set()
    for pno, boxes, failed in sorted(ocr_results, key=lambda r: r[0]):
        all_injection_texts.extend(ob.text for ob in boxes)
        ocr_boxes.extend(boxes)
        page_ocr_used[pno] = len(boxes) > 0
        if page_ocr_used[pno]:
            page_reports[pno].ocr_used = True
        if failed:
            ocr_failed_pages_from_ocr_gate.add(pno)
    if tiered:
        from stages.s2_verify.witness_tiers import run_tiers
        tr = await asyncio.to_thread(run_tiers, text_words, full_images, set(range(len(doc))) - w4,
                                     sha256, cfg, ocr_service)
        _apply_tiers(tr, text_words, ocr_boxes, all_injection_texts, ocr_regions, page_ocr_used,
                     ocr_failed_pages_from_ocr_gate)
        for pno in tr.used_pages:
            page_reports[pno].ocr_used = True
    _finalize_not_visible(text_words, flags, page_reports)

    # OCR failure only matters for pages that actually needed OCR (erase failed)
    ocr_needed_pages = {pno for pno, (_, _, needs) in page_images.items() if needs}
    # ADR-046: a page that needed OCR is a failure only if OCR did NOT then run on
    # it (it used to be flagged NEEDS_OCR/high and forced to REVIEW even when the
    # OCR witness read it fine)
    ocr_failure_pages = {p for p in ocr_needed_pages
                         if not page_ocr_used.get(p) or p in set(ocr_failed_pages_from_ocr_gate)}
    for pno in ocr_failure_pages:
        flags.append(("NEEDS_OCR", f"page {pno} OCR unavailable or required", "high", pno))
        page_reports[pno].needs_ocr = True

    # Pages where OCR succeeded (not in ocr_unavailable_pages) can verify text-layer words.
    # ocr_failed_pages (from run_ocr_gate) + ocr_needed_pages (erase failed) are unavailable.
    ocr_unavailable_pages = set(ocr_failed_pages_from_ocr_gate) | ocr_failure_pages
    # ADR-041 A4: record every attempted-and-failed OCR call (Informational, weight 0)
    for pno in sorted(ocr_failed_pages_from_ocr_gate):
        flags.append(("OCR_UNAVAILABLE", f"page {pno} OCR attempted and failed", "informational", pno))
    # A page is OCR-available ONLY if OCR actually ran on it (ADR-038).
    ocr_available_pages = {pno for pno, used in page_ocr_used.items() if used} - ocr_unavailable_pages
    matched, ocr_only = await asyncio.to_thread(
        classify_with_second_look,
        text_words, ocr_boxes, full_images, ocr_available_pages, ocr_regions, cfg, all_injection_texts,
    )
    _ocr_typography(ocr_only, full_images)
    for w in matched:
        if w.classification == MISMATCH:
            flags.append((MISMATCH, f"page {w.page} text/OCR mismatch", "medium", w.page))
        elif w.classification == TEXT_ONLY:
            flags.append((TEXT_ONLY, f"page {w.page} text-layer word not found by OCR", "high", w.page))

    # Add findings for words excluded from clean text (MISMATCH, TEXT_ONLY, NOT_VISIBLE)
    flags.extend(excluded_findings(matched))

    # ADR-046: text a naive parser reads but that is never painted (off-page,
    # clipped, hidden optional-content layer); its text also goes to the injection scan
    flags.extend(raw_layer_flags(doc, all_injection_texts))
    strong, weak = scan_injection_sources(doc, all_injection_texts)
    if strong:
        flags.append(("INJECTION_STRONG", "strong injection pattern detected", "high", None))

    # Aggregate per (rule, page) with caps before computing verdict
    flags = aggregate_flags(flags)
    verdict = compute_verdict(flags, strong, weak, cfg.weights)
    clean_text = build_clean_text(matched, ocr_only)
    block_records, clean_artifact_sha256 = _build_block_records(matched)

    # Parse status: QUARANTINE => PARSE_FAILED; OCR failure on needed page => PARTIAL
    if verdict.status == "QUARANTINE":
        parse_status = "PARSE_FAILED"
    elif ocr_failure_pages:
        parse_status = "PARTIAL"
        if verdict.status == "CLEAN":
            verdict = Verdict(status="REVIEW", score=verdict.score,
                              rules=verdict.rules + ["OCR_FAILURE"],
                              reasons=verdict.reasons + ["OCR failed on page(s) requiring OCR"])
    elif len(ocr_only) > 0:
        parse_status = "PARSED_WITH_WARNINGS"
    else:
        parse_status = "PARSED"

    return page_reports, flags, matched, ocr_only, clean_text, verdict, block_records, parse_status, clean_artifact_sha256