"""Tiered visual witness W2/W3 (ADR-042 Phase B).

Cheap witnesses run on everything; expensive OCR recognition runs only where
a cheaper witness raises doubt, plus a deterministic keyed sample:

  W0 text layer + cheap rules        (_process_page, every page)
  W1 render witness: ghost diff      (_process_page, every page)
  W2 text DETECTION on every page    (this module) - every text-layer line
     must overlap a detected text box
  W3 targeted RECOGNITION of line crops (this module), batched, for
       (a) lines with any W0/W1 flag,
       (b) lines with a word no W2 box covers,
       (c) lines with a word W1 marks NOT visible,
       (d) a sha256-keyed sample of K lines per page (ocr_sample_lines_per_page),
       (e) W2 boxes that contain no text-layer word (text inside images).
  W4 full-page OCR + second look      (existing gate) - only pages with no or
     too little text layer or a failed erase (+ the audit page when
     ocr_audit_min_one_page is on, kept one release as a fallback).

W3 readings are returned as ordinary OcrBox line boxes plus a region scope
per page, so the existing classify_text_layer matcher (same folding /
fuzzy rules) decides CORROBORATED / MISMATCH / TEXT_SOURCE; words outside
every recognised crop keep their W0+W1+W2 witnesses (trusted, as before).

NOT_VISIBLE needs confirmation: a word W1 marks not visible becomes visible
again when W3 reads it on its crop (returned in confirmed_visible).
Pure image/word work: no pymupdf access, safe in a worker thread.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Dict, List, Set

from rapidfuzz import fuzz

from stages.s2_verify.ocr import OcrBox, OcrUnavailable, _scale

# word flags that are evidence only (never a reason to spend recognition)
def _informational_flags() -> set:
    """Weight-0 evidence never selects a line for recognition (ADR-046: derived
    from the RULES registry, so new informational rules such as
    FORMAT_CHAR_ARTEFACT do not send every wkhtmltopdf line to W3)."""
    from stages.s2_verify.rules_engine import RULES
    return {"ICON_GLYPH", "COVERED_BY_SHAPE_INFO", "OCR_UNAVAILABLE", "NOT_VISIBLE_UNCONFIRMED"} | {
        k for k, v in RULES.items() if v[0] == "Informational" or float(v[1]) == 0.0}


INFORMATIONAL_FLAGS = _informational_flags()
MAX_ORPHAN_CROPS = 20


@dataclass
class TierResult:
    ocr_boxes: List[OcrBox] = field(default_factory=list)
    regions: Dict[int, List[list]] = field(default_factory=dict)   # page -> recognised crop rects (scope)
    used_pages: Set[int] = field(default_factory=set)
    failed_pages: Set[int] = field(default_factory=set)
    confirmed_visible: Set[str] = field(default_factory=set)
    stats: Dict[str, int] = field(default_factory=lambda: {"det_pages": 0, "lines": 0, "lines_recognised": 0,
                                                           "orphan_crops": 0})


def _overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _group_lines(words: List[dict]) -> List[List[dict]]:
    """Visual lines by y-centre, tolerance 0.5 x the line's word height."""
    ws = sorted(words, key=lambda w: ((w["bbox"][1] + w["bbox"][3]) / 2.0, w["bbox"][0]))
    lines: List[List[dict]] = []
    centres: List[float] = []
    for w in ws:
        yc = (w["bbox"][1] + w["bbox"][3]) / 2.0
        h = max(1.0, w["bbox"][3] - w["bbox"][1])
        if lines and abs(yc - centres[-1]) <= 0.5 * h:
            lines[-1].append(w)
            centres[-1] = sum((x["bbox"][1] + x["bbox"][3]) / 2.0 for x in lines[-1]) / len(lines[-1])
        else:
            lines.append([w])
            centres.append(yc)
    return [sorted(ln, key=lambda w: w["bbox"][0]) for ln in lines]


def _union(words: List[dict]) -> list:
    return [min(w["bbox"][0] for w in words), min(w["bbox"][1] for w in words),
            max(w["bbox"][2] for w in words), max(w["bbox"][3] for w in words)]


def _crop(img, rect_pts: list):
    scale = _scale()
    h, w = img.shape[:2]
    x0 = max(0, int(rect_pts[0] * scale))
    y0 = max(0, int(rect_pts[1] * scale))
    x1 = min(w, int(rect_pts[2] * scale) + 1)
    y1 = min(h, int(rect_pts[3] * scale) + 1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return img[y0:y1, x0:x1]


def _pad(rect: list) -> list:
    hgt = max(1.0, rect[3] - rect[1])
    return [rect[0] - 2.0, rect[1] - 0.25 * hgt, rect[2] + 2.0, rect[3] + 0.25 * hgt]


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def _dedupe_boxes(boxes: List[list], thr: float = 0.5) -> List[list]:
    """ADR-045: the detector can return two near-identical boxes for one line;
    recognising both put the line into clean text twice (OCR_ONLY duplicate).
    Keep the larger box of any pair with IoU > thr."""
    out: List[list] = []
    for b in sorted(boxes, key=lambda b: -((b[2] - b[0]) * (b[3] - b[1]))):
        if not any(_iou(b, o) > thr for o in out):
            out.append(b)
    return sorted(out, key=lambda b: (b[1], b[0]))


def _owner_line(box, line_rects: List[list]):
    """Index of the text line whose vertical range contains the box's centre
    (closest centre on ties), or None. Padded line rects overlap the next line,
    so 'any overlap' gave one detection box to two lines (ADR-045)."""
    yc = (box[1] + box[3]) / 2.0
    best, best_d = None, None
    for i, r in enumerate(line_rects):
        if r[1] <= yc <= r[3] and box[0] < r[2] and r[0] < box[2]:
            d = abs(yc - (r[1] + r[3]) / 2.0)
            if best_d is None or d < best_d:
                best, best_d = i, d
    return best


SAMPLE_WINDOW_PT = 150.0


def _sample_window(words: List[dict], sha256: str, pno: int, line_idx: int) -> List[dict]:
    """Deterministic (sha-keyed) run of consecutive words, <= SAMPLE_WINDOW_PT wide."""
    if not words:
        return words
    if words[-1]["bbox"][2] - words[0]["bbox"][0] <= SAMPLE_WINDOW_PT:
        return words
    starts = [j for j in range(len(words))]
    key = int(hashlib.sha256(f"{sha256}:{pno}:{line_idx}:win".encode()).hexdigest(), 16)
    j0 = starts[key % len(starts)]
    win = [words[j0]]
    for w in words[j0 + 1:]:
        if w["bbox"][2] - win[0]["bbox"][0] > SAMPLE_WINDOW_PT:
            break
        win.append(w)
    return win


def _sample(sha256: str, pno: int, n_lines: int, k: int) -> Set[int]:
    if k <= 0 or n_lines == 0:
        return set()
    ranked = sorted(range(n_lines), key=lambda i: hashlib.sha256(f"{sha256}:{pno}:{i}".encode()).hexdigest())
    return set(ranked[:k])


def _reads_word(word_text: str, rec_text: str, threshold: float) -> bool:
    from stages.s2_verify.verdict_engine import _cmp
    wt = _cmp(word_text)
    if not wt:
        return False
    rt = _cmp(rec_text)
    if not rt:
        return False
    # ADR-046: WHOLE tokens only. A substring test marked hidden white "Java",
    # "Go", "AI" as visible because the visible part of the line said
    # "JavaScript", "Golang", "Airflow".
    import re as _re
    toks = [_cmp(t) for t in _re.split(r"[\s/|,;:()\[\]]+", rec_text)]
    return any(t and (t == wt or (len(wt) >= 4 and fuzz.ratio(wt, t) >= threshold)) for t in toks)


# a word drawn at (near) background colour or (near) zero opacity is hidden even
# when OCR manages to read the faint pixels (#F7F7F7 on white has ratio ~1.07)
CONFIRM_MIN_CONTRAST = 1.25
CONFIRM_MIN_ALPHA = 0.1


def _may_confirm(w: dict) -> bool:
    cr = w.get("contrast_ratio")
    alpha = w.get("alpha")
    if cr is not None and float(cr) < CONFIRM_MIN_CONTRAST:
        return False
    if alpha is not None and float(alpha) < CONFIRM_MIN_ALPHA:
        return False
    return True


def run_tiers(text_words: List[dict], full_images: dict, pages: Set[int], sha256: str, cfg,
              ocr_service) -> TierResult:
    """W2 + W3 for the given (non-W4) pages."""
    res = TierResult()
    k = int(getattr(cfg, "ocr_sample_lines_per_page", 8))
    threshold = float(getattr(cfg, "fuzzy_threshold", 85))
    by_page: Dict[int, List[dict]] = {}
    for w in text_words:
        by_page.setdefault(w["page"], []).append(w)
    for pno in sorted(pages):
        words = [w for w in by_page.get(pno, []) if str(w.get("text", "")).strip()]
        img = full_images.get(pno)
        if not words or img is None:
            continue
        # ---- W2: text detection ----
        try:
            det_boxes = ocr_service.detect_text(img)
        except OcrUnavailable:
            res.failed_pages.add(pno)
            continue
        res.stats["det_pages"] += 1
        det_boxes = _dedupe_boxes([list(b) for b in det_boxes])
        lines = _group_lines(words)
        line_rects = [_union(ln) for ln in lines]
        box_owner = {bi: _owner_line(b, line_rects) for bi, b in enumerate(det_boxes)}
        res.stats["lines"] += len(lines)
        sample = _sample(sha256, pno, len(lines), k)
        selected: List[tuple] = []  # (rect, line_words or None)
        for i, ln in enumerate(lines):
            if any(w.get("overflow_dup") for w in ln):
                continue   # half-drawn page-break line, repeated on the next page (ADR-046)
            text_words_ln = [w for w in ln if not w.get("icon_glyph")]
            unboxed = any(not any(_overlaps(w["bbox"], b) for b in det_boxes) for w in text_words_ln)
            flagged = any(f not in INFORMATIONAL_FLAGS for w in ln for f in w.get("flags", []))
            not_visible = any(w.get("visible") is False for w in ln)
            if flagged or unboxed or not_visible:
                selected.append((_pad(_union(ln)), ln, i))
            elif i in sample:
                # ADR-046: a SAMPLED (unflagged) line is checked on a window of
                # consecutive words <= SAMPLE_WINDOW_PT wide, not the whole line:
                # recognition cost grows with crop width (a full-width line is
                # ~1100 px) and the sample was 90% of all W3 crops. The scope is
                # the window, so only the words in it are judged.
                win = _sample_window(sorted(ln, key=lambda w: w["bbox"][0]), sha256, pno, i)
                selected.append((_pad(_union(win)), win, None))
        # (e) detected text with no text-layer word inside (text in images)
        orphans = [b for b in det_boxes if not any(_overlaps(w["bbox"], b) for w in words)]
        for b in orphans[:MAX_ORPHAN_CROPS]:
            selected.append((_pad(list(b)), None, None))
            res.stats["orphan_crops"] += 1
        # Crops: the W2 boxes overlapping each selected line (tight, as the
        # full pipeline crops - padded text-layer bboxes misread bold lines);
        # the padded line rect only when no box covers the line. Scope = the
        # line rect, so every word of a selected line is judged.
        crops, crop_rects, crop_line = [], [], []
        scopes: List[list] = []
        taken: Set[int] = set()
        for li, (rect, ln, line_idx) in enumerate(selected):
            if ln is not None and line_idx is None:
                # ADR-046 sampled window: tight scope (no x padding, so the
                # neighbouring words outside the window are never judged) and a
                # direct crop clamped to the line +-10% height
                ur = _union(ln)
                scopes.append([round(v, 2) for v in ur])
                m = 0.1 * max(1.0, ur[3] - ur[1])
                c = _crop(img, [ur[0] - 1.0, ur[1] - m, ur[2] + 1.0, ur[3] + m])
                if c is not None:
                    crops.append(c)
                    crop_rects.append([round(v, 2) for v in ur])
                    crop_line.append(li)
                continue
            if ln is not None:
                # ADR-045: scope = the line's own word extent (x padded only).
                # The vertically padded rect reached the next line, whose
                # words were then judged against OCR text of this line and
                # raised TEXT_SOURCE / MISMATCH (a clean CV was quarantined).
                ur = _union(ln)
                scopes.append([round(rect[0], 2), round(ur[1], 2), round(rect[2], 2), round(ur[3], 2)])
            else:
                scopes.append([round(v, 2) for v in rect])
            # boxes owned by THIS line (centre inside its vertical range)
            hits = [bi for bi, b in enumerate(det_boxes)
                    if box_owner.get(bi) == line_idx and _overlaps(rect, b)] if ln is not None else []
            if ln is None:
                hits = [bi for bi, b in enumerate(det_boxes) if b == rect[:0] or _overlaps(rect, b)][:1]
            used_any = False
            for bi in hits:
                if bi in taken:
                    continue
                b = det_boxes[bi]
                y0, y1 = b[1] - 1.0, b[3] + 1.0
                if line_idx is not None:
                    # ADR-045: detection boxes are taller than the line (unclip);
                    # crop within the owning line +-10% so the next line's
                    # ascenders do not corrupt recognition ("2020 - 2023" was
                    # read as "2020 3" when the next line started 1 pt below).
                    lr = line_rects[line_idx]
                    m = 0.1 * max(1.0, lr[3] - lr[1])
                    y0, y1 = max(y0, lr[1] - m), min(y1, lr[3] + m)
                c = _crop(img, [b[0] - 1.0, y0, b[2] + 1.0, y1])
                if c is None:
                    continue
                taken.add(bi)
                crops.append(c)
                crop_rects.append([round(v, 2) for v in b])
                crop_line.append(li)
                used_any = True
            if not used_any:
                c = _crop(img, rect)
                if c is not None:
                    crops.append(c)
                    crop_rects.append([round(v, 2) for v in rect])
                    crop_line.append(li)
        if not crops:
            continue
        # ---- W3: batched recognition of the selected crops ----
        try:
            reads = ocr_service.recognize_crops(crops)
        except OcrUnavailable:
            res.failed_pages.add(pno)
            continue
        res.used_pages.add(pno)
        res.stats["lines_recognised"] += len(selected)
        line_text: Dict[int, List[str]] = {}
        for rect, li, (text, score) in zip(crop_rects, crop_line, reads):
            if text.strip():
                res.ocr_boxes.append(OcrBox(page=pno, bbox=list(rect), text=text, confidence=round(score, 3)))
                line_text.setdefault(li, []).append(text)
        # ADR-046: a selected line whose crops all came back EMPTY was not read
        # (a crop OCR could not use), which is no evidence against its words. It
        # gets no scope, so its words keep their W0+W1 witnesses instead of all
        # becoming TEXT_SOURCE (High): one such line QUARANTINED a clean public CV.
        res.regions[pno] = [scopes[li] for li in range(len(selected)) if line_text.get(li)]
        res.stats["lines_unread"] = res.stats.get("lines_unread", 0) + sum(
            1 for li in range(len(selected)) if not line_text.get(li))
        for li, (rect, ln, _idx) in enumerate(selected):
            if ln is None:
                continue
            text = " ".join(line_text.get(li, []))
            for w in ln:  # NOT_VISIBLE confirmation (B3)
                if (w.get("visible") is False and text.strip() and _may_confirm(w)
                        and _reads_word(w.get("text", ""), text, threshold)):
                    res.confirmed_visible.add(w["word_id"])
    return res
