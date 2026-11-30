from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import List, Optional, Tuple

from rapidfuzz import fuzz

from app.config import config
from stages.s2_verify.rules_engine import scan_document_texts, RULES, aggregate_flags
from stages.s2_verify.ocr import OcrBox

VERIFIED = "CORROBORATED"
CORROBORATED_RENDER = "CORROBORATED_RENDER"
OCR_ONLY = "OCR_ONLY"
MISMATCH = "UNCORROBORATED_TEXT_MISMATCH"
TEXT_ONLY = "TEXT_SOURCE"
NOT_VISIBLE = "UNCORROBORATED_NOT_VISIBLE"
ICON_GLYPH = "ICON_GLYPH"


def _iou(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - inter
    if union <= 0:
        return 0.0
    return inter / union


def _fuzzy(t1: str, t2: str) -> float:
    if not t1 or not t2:
        return 0.0
    return fuzz.ratio(t1, t2)


@dataclass
class MatchedWord:
    word_id: str
    page: int
    bbox: Tuple[float, float, float, float]
    text: str
    source: str
    visible: bool
    flags: List[str]
    classification: str  # VERIFIED | OCR_ONLY | MISMATCH | TEXT_ONLY | None (ocr-only words)
    # Optional typography data (Stage 4 support — additive, defaults None)
    size: Optional[float] = None
    bold: Optional[bool] = None
    color: Optional[int] = None
    font: Optional[str] = None


_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u201c": '"', "\u201d": '"', "\u00ab": '"', "\u00bb": '"'})
_ICON_FONT_RE = re.compile(r"awesome|icon|symbol|dingbat|wingding|fontello|glyph|material|zapf", re.I)


def _fold(t: str) -> str:
    """Comparison-only normalisation (never changes clean_text): NFKD accent
    folding, drop combining marks and spacing diacritics (LaTeX-style
    "`a", "Aoˆut", "D´ec."), straighten quotes, lower-case, strip punctuation."""
    t = (t or "").translate(_QUOTES)
    # spacing diacritics (` ´ ¨ ¯ ¸ and the U+02B0-U+02FF modifier block) are
    # dropped BEFORE NFKD, which would otherwise turn them into space + mark
    t = "".join(c for c in t if not (c in "`´¨¯¸" or 0x02B0 <= ord(c) <= 0x02FF))
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if unicodedata.category(c) not in ("Mn", "Sk"))
    return t.strip().strip(".,;:!?()[]{}<>\"'|•●◦·-–—").lower()


# Classic OCR confusables, folded for COMPARISON only: I/l/1/| and O/0.
_CONFUSABLE = str.maketrans({"l": "i", "1": "i", "|": "i", "!": "i", "0": "o"})


def _cmp(t: str) -> str:
    return _fold(t).translate(_CONFUSABLE)


def _norm_tok(t: str) -> str:
    return _cmp(t)


def _is_icon_glyph(w: dict, folded: str) -> bool:
    """Icon-font glyphs (FontAwesome & co.) OCR cannot read as text."""
    raw = str(w.get("text") or "").strip()
    if bool(_ICON_FONT_RE.search(str(w.get("font") or ""))) and (len(raw) <= 2 or len(folded) <= 2):
        return True
    # ADR-041 A3: one definition shared with the cheap rules
    from stages.s2_verify.rules_engine import is_icon_glyph_word, _is_private_use
    if not is_icon_glyph_word(raw, w.get("font") or ""):
        return False
    # ADR-045: a bullet / dash in a TEXT font ("2020 - 2023", "- Built APIs",
    # "|") is real punctuation. It keeps the rule-level ICON_GLYPH treatment
    # (weight 0, never NOT_VISIBLE / GARBLED) but is not dropped from clean text
    # here; the normal witness flow below decides (inside an OCR line ->
    # corroborated; outside every line of an OCRed region -> ICON_GLYPH).
    return bool(_ICON_FONT_RE.search(str(w.get("font") or ""))) or any(_is_private_use(c) for c in raw)


def _line_tokens(ob: OcrBox) -> List[Tuple[str, Tuple[float, float, float, float]]]:
    """Split an OCR LINE box into tokens with bboxes estimated proportionally
    to character offsets (OCR engines return line-level boxes)."""
    text = ob.text or ""
    x0, y0, x1, y1 = ob.bbox
    n = max(len(text), 1)
    width = max(x1 - x0, 0.0)
    out = []
    pos = 0
    for tok in text.split():
        i = text.find(tok, pos)
        if i < 0:
            i = pos
        j = i + len(tok)
        pos = j
        out.append((tok, (round(x0 + width * i / n, 2), y0, round(x0 + width * j / n, 2), y1)))
    return out


def _centre_in(bbox, box, margin: float) -> bool:
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    return (box[0] - margin) <= cx <= (box[2] + margin) and (box[1] - margin) <= cy <= (box[3] + margin)


def _char_at_position(ch: str, bbox, lines: List[OcrBox], margin: float, window: int = 2):
    """Single-character word: the OCR line containing its centre has the same
    (folded) character at the proportional position (+/- window chars).
    Returns the matching line's position in `lines`, or None."""
    cx = (bbox[0] + bbox[2]) / 2.0
    for li, ob in enumerate(lines):
        if not _centre_in(bbox, ob.bbox, margin):
            continue
        text = ob.text
        width = ob.bbox[2] - ob.bbox[0]
        if width <= 0 or not text:
            continue
        idx = int((cx - ob.bbox[0]) / width * len(text))
        seg = text[max(0, idx - window): idx + window + 1]
        if ch in "".join(_cmp(c) for c in seg):
            return li
    return None


def classify_text_layer(
    text_words: List[dict],
    ocr_boxes: List[OcrBox],
    ocr_available_pages: set | None = None,
    iou_threshold: float | None = None,
    fuzzy_threshold: int | None = None,
    ocr_regions: dict | None = None,
) -> tuple[List[MatchedWord], List[OcrBox]]:
    """3.8 Match text-layer words to OCR boxes.

    1. Same page only (an OCR box never corroborates a word on another page).
    2. IoU path first (word-level OCR boxes): IoU >= iou_threshold, then
       fuzzy ratio decides CORROBORATED vs MISMATCH.
    3. Line path (line-level OCR boxes): the word's bbox centre lies inside an
       OCR line (+ ocr_margin) and its text fuzzy-matches a token of that line
       (partial_ratio >= fuzzy_threshold) -> CORROBORATED; inside a line but no
       token matches -> MISMATCH.
    An OCR line is consumed only for the tokens its words cover; unmatched
    lines, and unmatched tokens of partly-matched lines, stay OCR_ONLY.

    ocr_available_pages: words on pages where OCR did not run are trusted.
    ocr_regions: optional {page: [region_bbox, ...]} for region-only OCR; on
    such pages only words inside an OCRed region can become TEXT_SOURCE /
    MISMATCH, words outside are trusted (render witness) as before.
    """
    if iou_threshold is None:
        iou_threshold = config.iou_threshold
    if fuzzy_threshold is None:
        fuzzy_threshold = config.fuzzy_threshold
    margin = float(getattr(config, "ocr_margin", 4) or 0)

    by_page: dict = defaultdict(list)
    for idx, ob in enumerate(ocr_boxes):
        by_page[ob.page].append(idx)
    tokens = {idx: _line_tokens(ob) for idx, ob in enumerate(ocr_boxes)}
    used_tokens: dict = defaultdict(set)   # ocr idx -> token indices consumed
    used_whole: set = set()                # ocr idx consumed entirely (IoU path)
    char_hit_lines: set = set()            # ocr idx corroborating single-letter words

    matched: List[MatchedWord] = []

    def _emit(w, bbox, text, visible, flags, classification):
        matched.append(MatchedWord(
            w.get("word_id", ""), w.get("page", 0), bbox, text, w.get("source", "text_layer"),
            visible, flags, classification,
            size=w.get("size"), bold=w.get("bold"), color=w.get("color"), font=w.get("font"),
        ))

    for w in text_words:
        bbox = tuple(w["bbox"])
        text = w.get("text", "")
        visible = w.get("visible", True)
        flags = list(w.get("flags", []))
        page = w.get("page", 0)
        candidates = by_page.get(page, [])
        folded = _fold(text)
        if visible and _is_icon_glyph(w, folded):
            _emit(w, bbox, text, visible, flags, ICON_GLYPH)
            continue
        # Region-only OCR: only words inside an OCRed region can be TEXT_SOURCE/MISMATCH
        in_scope = True
        if ocr_regions is not None and page in ocr_regions:
            in_scope = any(_centre_in(bbox, r, margin) for r in ocr_regions[page])

        # (2) IoU path
        best, best_iou = None, 0.0
        for idx in candidates:
            iou = _iou(bbox, tuple(ocr_boxes[idx].bbox))
            if iou >= iou_threshold and iou > best_iou:
                best_iou, best = iou, idx
        if best is not None and len(tokens[best]) <= 1:
            used_whole.add(best)
            if _fuzzy(_cmp(text), _cmp(ocr_boxes[best].text)) >= fuzzy_threshold or not in_scope:
                classification = VERIFIED
            else:
                classification = MISMATCH
                flags.append(MISMATCH)
            _emit(w, bbox, text, visible, flags, classification)
            continue

        # (3) Line path
        wt = _cmp(text) if any(c.isalnum() for c in folded) else ""
        line_hit = False
        best_line = None  # (score, idx, tok_i)
        line_h = max(bbox[3] - bbox[1], 1.0)
        best_key = None
        for idx in candidates:
            if not _centre_in(bbox, ocr_boxes[idx].bbox, margin):
                continue
            line_hit = True
            if not wt:
                continue
            for ti, (tok, tb) in enumerate(tokens[idx]):
                nt = _norm_tok(tok)
                if not nt:
                    continue
                # token's estimated x-range must overlap the word (slack: 2 line
                # heights or 3% of the OCR line width, char-proportional estimate)
                slack = max(2 * line_h, 0.03 * (ocr_boxes[idx].bbox[2] - ocr_boxes[idx].bbox[0]))
                near = tb[0] - slack <= bbox[2] and bbox[0] <= tb[2] + slack
                elision_parts = [x for x in nt.split("'") if x] if "'" in nt else []
                if ti in used_tokens[idx]:
                    # a glued OCR token ("inLinkedinYoutube") may cover several words
                    if near and len(wt) >= 2 and wt in nt and len(nt) > len(wt):
                        score = 90.0  # reuse of a glued token ranks below fresh matches
                    else:
                        continue
                elif near and len(wt) >= 2 and wt in nt and wt != nt:
                    score = 95.0  # containment at the same position (exact equality ranks higher)
                elif near and wt in elision_parts:
                    score = 95.0  # French elision: "l'" + "Universite" read as "I'Universite"
                else:
                    score = fuzz.partial_ratio(wt, nt) if len(wt) <= len(nt) else fuzz.partial_ratio(nt, wt)
                    # partial_ratio of a tiny fragment is meaningless: require the
                    # shorter string to cover most of the longer one
                    if min(len(wt), len(nt)) < 0.6 * max(len(wt), len(nt)):
                        score = min(score, fuzz.ratio(wt, nt))
                key = (score >= fuzzy_threshold, near, score)
                if best_key is None or key > best_key:
                    best_key = key
                    best_line = (score, idx, ti)
        if best_line is not None and best_line[0] >= fuzzy_threshold:
            used_tokens[best_line[1]].add(best_line[2])
            _emit(w, bbox, text, visible, flags, VERIFIED)
            continue
        li = _char_at_position(wt, bbox, [ocr_boxes[i] for i in candidates], margin) if (line_hit and len(wt) == 1) else None
        if li is not None:
            # letter-spaced heading ("D I P L O M E S") read by OCR as one word
            char_hit_lines.add(candidates[li])
            _emit(w, bbox, text, visible, flags, VERIFIED)
            continue
        if line_hit and wt and visible and not in_scope:
            _emit(w, bbox, text, visible, flags, VERIFIED)
            continue
        if line_hit and wt and visible:
            flags.append(MISMATCH)
            _emit(w, bbox, text, visible, flags, MISMATCH)
            continue
        if line_hit and not wt:
            # punctuation-only word inside an OCR line: corroborated by the line
            _emit(w, bbox, text, visible, flags, VERIFIED if visible else None)
            continue
        ocr_checked = in_scope and (ocr_available_pages is None or page in ocr_available_pages)
        if visible and not wt and ocr_checked:
            # bullet / dash glyph outside every OCR line of an OCRed region:
            # OCR never reads these
            _emit(w, bbox, text, visible, flags, ICON_GLYPH)
            continue
        # A punctuation word ("|", "/", ",") on a page or region OCR never
        # looked at keeps its render witness like any other word: falls through
        # to the trusted path below (ADR-045: separators were lost from clean
        # text whenever the tiered witness skipped the line).

        # No OCR evidence for this word
        if visible:
            # Not OCRed (page or region): keep the render witness (ghost-diff /
            # contrast) as before -> trusted
            trusted = (ocr_available_pages is not None and page not in ocr_available_pages) or not in_scope
            if trusted:
                classification = VERIFIED
            else:
                flags.append(TEXT_ONLY)
                classification = TEXT_ONLY
        else:
            classification = None  # hidden text, already flagged; do not emit as token
        _emit(w, bbox, text, visible, flags, classification)

    # Glyph words (icons / bullets): OCR often reads them as "o", "C", "in" ...
    glyph_boxes: dict = defaultdict(list)
    for mw in matched:
        if mw.classification == ICON_GLYPH:
            h = max(mw.bbox[3] - mw.bbox[1], 1.0)
            glyph_boxes[mw.page].append((mw.bbox[0] - h, mw.bbox[1] - h / 2, mw.bbox[2] + h, mw.bbox[3] + h / 2))

    def _is_glyph_reading(page, tok, tb) -> bool:
        if len(_fold(tok)) > 2:
            return False
        return any(_centre_in(tb, g, 0.0) for g in glyph_boxes.get(page, []))

    # Unmatched OCR: whole lines nobody touched, plus leftover tokens of lines
    # that were partly consumed (only tokens with alphanumerics).
    unmatched: List[OcrBox] = []
    for idx, ob in enumerate(ocr_boxes):
        if idx in used_whole:
            continue
        used = used_tokens.get(idx)
        if not used and idx in char_hit_lines and len(tokens[idx]) == 1:
            continue  # letter-spaced heading line covered letter by letter
        if not used:
            toks = tokens[idx]
            if len(toks) == 1 and _is_glyph_reading(ob.page, toks[0][0], toks[0][1]):
                continue
            unmatched.append(ob)
            continue
        for ti, (tok, tb) in enumerate(tokens[idx]):
            if ti in used or not any(c.isalnum() for c in tok):
                continue
            if _is_glyph_reading(ob.page, tok, tb):
                continue
            unmatched.append(OcrBox(page=ob.page, bbox=list(tb), text=tok, confidence=ob.confidence))
    return matched, unmatched


def compute_verdict(
    flags: List[tuple],
    strong_injection: bool,
    weak_score: float,
    weights: dict,
) -> object:
    """3.10 Verdict: strong injection => QUARANTINE. Weighted score > threshold => REVIEW.
    flags: list of (rule_id, evidence, severity[, page]). Uses RULES registry weights
    with fallback to the weights parameter. Hard rules trigger immediate QUARANTINE."""
    from app.schemas import Verdict, Finding
    from collections import Counter

    # Aggregate per (rule_id, page) with caps
    flags = aggregate_flags(flags)

    score = 0.0
    rules = []
    reasons = []
    findings = []

    # Check hard rules first
    for flag in flags:
        rule_id = flag[0]
        rule_entry = RULES.get(rule_id)
        if rule_entry and rule_entry[3]:  # hard rule
            status = "QUARANTINE"
            reasons.insert(0, f"HARD_RULE: {rule_id}")
            # Add finding for hard rule
            page = flag[3] if len(flag) > 3 else None
            severity_raw = flag[2] if len(flag) > 2 else "High"
            severity = severity_raw.capitalize() if severity_raw else "High"
            evidence = flag[1] if len(flag) > 1 else ""
            findings.append(Finding(rule_id=rule_id, evidence=evidence, severity=severity, page=page))
            return Verdict(status=status, score=10.0, rules=[rule_id], reasons=reasons, findings=findings)

    # Strong injection => immediate QUARANTINE (hard rule equivalent)
    if strong_injection:
        status = "QUARANTINE"
        findings.append(Finding(rule_id="INJECTION_STRONG", evidence="strong injection pattern detected", severity="High", page=None))
        return Verdict(status=status, score=10.0, rules=["INJECTION_STRONG"], reasons=["INJECTION_STRONG: strong injection pattern detected"], findings=findings)

    # Count flags per rule_id (after aggregation)
    rule_counts = Counter(flag[0] for flag in flags)
    # ADR-046: weak injection hits were computed and then ignored (weak_score was
    # never used). Each distinct weak pattern now adds the INJECTION_WEAK weight.
    if weak_score and weak_score > 0:
        flags = list(flags) + [("INJECTION_WEAK", f"{int(weak_score)} weak injection pattern(s)", "low", None)]
        rule_counts["INJECTION_WEAK"] = 1

    # Compute weighted score: weight per rule family (not per occurrence)
    # The cap in RULES limits flag emission; weight is the family's total contribution
    for rule_id, count in rule_counts.items():
        rule_entry = RULES.get(rule_id)
        if rule_entry:
            w = float(rule_entry[1])
        else:
            w = float(weights.get(rule_id, weights.get(rule_id.lower(), 1.0)))
        if rule_id == "INJECTION_WEAK":
            w *= min(3.0, float(weak_score or 1.0))
        score += w
        # Only add unique rule_ids to rules list
        if rule_id not in rules:
            rules.append(rule_id)
        # Add reason for this rule_id (use first flag's evidence)
        for flag in flags:
            if flag[0] == rule_id:
                reasons.append(f"{rule_id}: {flag[1] if len(flag) > 1 else ''}")
                # Add finding for this rule
                page = flag[3] if len(flag) > 3 else None
                severity_raw = flag[2] if len(flag) > 2 else "Medium"
                severity = severity_raw.capitalize() if severity_raw else "Medium"
                # ADR-046: the registry is the single source of a rule's severity
                # (Stage 3 re-scores findings by severity; an emitter saying
                # "medium" for a Low rule pushed clean CVs to REVIEW there)
                if rule_entry:
                    severity = rule_entry[0]
                evidence = flag[1] if len(flag) > 1 else ""
                findings.append(Finding(rule_id=rule_id, evidence=evidence, severity=severity, page=page))
                break

    # Add threshold reason
    if score >= config.quarantine_threshold:
        status = "QUARANTINE"
        reasons.insert(0, f"weighted_score={score:.2f} >= quarantine_threshold={config.quarantine_threshold}")
    elif score >= config.review_threshold:
        status = "REVIEW"
        reasons.insert(0, f"weighted_score={score:.2f} >= review_threshold={config.review_threshold}")
    else:
        status = "CLEAN"

    # Deduplicate reasons: keep threshold reason (at index 0) + unique rule:evidence pairs
    if reasons:
        threshold_reason = reasons[0] if reasons[0].startswith(("HARD_RULE:", "INJECTION_STRONG:", "weighted_score=")) else None
        rule_reasons = reasons[1:] if threshold_reason else reasons

        # Deduplicate rule_reasons while preserving order
        seen_reasons = set()
        unique_rule_reasons = []
        for r in rule_reasons:
            if r not in seen_reasons:
                seen_reasons.add(r)
                unique_rule_reasons.append(r)

        # Reconstruct reasons: threshold_reason first (if exists), then unique rule reasons
        if threshold_reason:
            reasons = [threshold_reason] + unique_rule_reasons
        else:
            reasons = unique_rule_reasons

    # Deduplicate findings by rule_id (keep first occurrence)
    seen_finding_rules = set()
    unique_findings = []
    for f in findings:
        if f.rule_id not in seen_finding_rules:
            seen_finding_rules.add(f.rule_id)
            unique_findings.append(f)
    findings = unique_findings

    return Verdict(status=status, score=round(score, 2), rules=rules, reasons=reasons, findings=findings)


UNREADABLE_PT = 3.0


def is_unreadable(w) -> bool:
    """ADR-046: words no reader can see even though they are 'visible' pixels:
    squeezed glyphs (COMPRESSED_TEXT) or a font under 3 pt. They raise findings
    and never reach clean_text / Stages 4-5."""
    flags = getattr(w, "flags", None) or []
    size = getattr(w, "size", None)
    return "COMPRESSED_TEXT" in flags or (size is not None and 0 < float(size) < UNREADABLE_PT)


def build_clean_text(matched: List[MatchedWord], ocr_only: List[OcrBox]) -> str:
    """3.11 clean_text = VERIFIED + CORROBORATED_RENDER + OCR_ONLY words in reading order.
    Sort blocks, split columns by x-gap.
    Excludes MISMATCH, TEXT_ONLY, NOT_VISIBLE (raise findings via excluded_findings)."""
    words = []
    for w in matched:
        if w.classification in (VERIFIED, CORROBORATED_RENDER) and w.visible and not is_unreadable(w):
            words.append(w)
    for ob in ocr_only:
        words.append(
            MatchedWord(
                word_id=f"ocr-{ob.page}-{round(ob.bbox[0])}-{round(ob.bbox[1])}",
                page=ob.page,
                bbox=tuple(ob.bbox),
                text=ob.text,
                source="ocr",
                visible=True,
                flags=[],
                classification=OCR_ONLY,
            )
        )
    if not words:
        return ""
    return _reading_order_text(words)


def excluded_findings(matched: List[MatchedWord]) -> List[tuple]:
    """Return flags for MISMATCH/TEXT_ONLY/NOT_VISIBLE words excluded from clean text."""
    flags: List[tuple] = []
    for w in matched:
        if w.classification == MISMATCH:
            flags.append((MISMATCH, f"page {w.page} text/OCR mismatch", "medium", w.page))
        elif w.classification == TEXT_ONLY:
            flags.append((TEXT_ONLY, f"page {w.page} text-layer word not found by OCR", "high", w.page))
        elif not w.visible:
            flags.append((NOT_VISIBLE, f"page {w.page} word not visible", "high", w.page))
    return flags


def _assign_columns(words: List[MatchedWord]) -> dict:
    """XY-cut column detection (Phase 0 multi-column-safe).

    Improvement over the previous fixed-80pt threshold:
    - We collect inter-word gaps within the same y-band (same visual row)
      and cluster them.  A gap midpoint is a true column break only when it
      appears in >=2 distinct rows (spanning multiple lines), so a single
      wide gap such as a right-aligned date on a single line does NOT create
      a spurious column split.
    - Minimum gutter: max(36pt, 3x median line height).
    """
    if not words:
        return {}

    # Estimate median line height from words
    heights = [w.bbox[3] - w.bbox[1] for w in words if w.bbox[3] > w.bbox[1]]
    heights_s = sorted(heights) if heights else [12.0]
    mh = heights_s[len(heights_s) // 2]
    min_gutter = max(36.0, 3.0 * mh)

    # Group words into y-bands (tolerance = 0.5x mh)
    y_tol = max(4.0, min(20.0, 0.5 * mh))
    bands: List[List[MatchedWord]] = []
    band_reps: List[float] = []
    for w in sorted(words, key=lambda w: w.bbox[1]):
        y0 = w.bbox[1]
        matched = None
        for bi, rep in enumerate(band_reps):
            if abs(y0 - rep) <= y_tol:
                matched = bi
                break
        if matched is None:
            bands.append([])
            band_reps.append(y0)
            matched = len(bands) - 1
        bands[matched].append(w)

    # Collect gutter representatives from each band.
    # We use the x0 of the RIGHT word (column start x) rather than the
    # midpoint, so clustering is robust when the left-column width varies.
    gutter_x0s: List[float] = []
    for band in bands:
        band_x = sorted(band, key=lambda w: w.bbox[0])
        for i in range(1, len(band_x)):
            gap = band_x[i].bbox[0] - band_x[i - 1].bbox[2]
            if gap >= min_gutter:
                gutter_x0s.append(band_x[i].bbox[0])

    # Cluster by x0 of right segment with tolerance = min_gutter (generous).
    # A cluster appearing in >=2 bands is a real column break;
    # the break coordinate is the minimum x0 in that cluster.
    column_breaks: List[float] = []
    if gutter_x0s:
        gutter_x0s.sort()
        clusters: List[List[float]] = [[gutter_x0s[0]]]
        for g in gutter_x0s[1:]:
            if g - clusters[-1][-1] <= min_gutter:
                clusters[-1].append(g)
            else:
                clusters.append([g])
        for cl in clusters:
            if len(cl) >= 2:
                column_breaks.append(min(cl))

    # ADR-045: a full-width line (name / contact header) that runs across the
    # break with ordinary word spacing stays whole in column 0 (per page).
    from stages.layout_gutters import spanning_words
    full_width: set = set()
    if column_breaks:
        by_page: dict = defaultdict(list)
        for w in words:
            by_page[w.page].append(w)
        for pws in by_page.values():
            full_width |= spanning_words(pws, column_breaks)

    word_columns = {}
    for w in words:
        x0 = w.bbox[0]
        col_id = 0 if id(w) in full_width else sum(1 for bp in column_breaks if x0 >= bp)
        word_columns[id(w)] = col_id
    return word_columns


def _reading_order_text(words: List[MatchedWord]) -> str:
    """3.11 clean_text in column reading order (Phase 0 multi-column-safe).

    Uses the improved _assign_columns (XY-cut with gutter-clustering) so
    right-aligned dates stay on the same line as their entry and are not
    split into a phantom second column.

    Order: columns left-to-right, lines top-to-bottom within each column,
    words left-to-right within each line.
    """
    if not words:
        return ""
    if getattr(config, "column_gutter_detection", False):
        return _reading_order_text_gutter(words)

    # Estimate y-band tolerance from median line height
    heights = [w.bbox[3] - w.bbox[1] for w in words if w.bbox[3] > w.bbox[1]]
    heights_s = sorted(heights) if heights else [12.0]
    mh = heights_s[len(heights_s) // 2]
    y_tol = max(4.0, min(20.0, 0.5 * mh))

    word_columns = _assign_columns(words)
    columns: dict[int, list] = defaultdict(list)
    for w in words:
        columns[word_columns.get(id(w), 0)].append(w)

    output_lines = []
    for col_id in sorted(columns.keys()):
        col_words = columns[col_id]
        # Group into y-bands (font-height-relative, same as _assign_columns)
        band_map: dict[tuple[int, float], list] = {}
        band_keys_ordered: list[tuple[int, float]] = []
        for w in sorted(col_words, key=lambda w: w.bbox[1]):
            if not w.text.strip():
                continue
            pg = w.page
            y0 = w.bbox[1]
            matched_key = None
            for bk in band_keys_ordered:
                if bk[0] == pg and abs(y0 - bk[1]) <= y_tol:
                    matched_key = bk
                    break
            if matched_key is None:
                matched_key = (pg, y0)
                band_keys_ordered.append(matched_key)
                band_map[matched_key] = []
            band_map[matched_key].append(w)
        band_keys_ordered.sort()
        for bk in band_keys_ordered:
            line_words = sorted(band_map[bk], key=lambda w: round(w.bbox[0]))
            output_lines.append(" ".join(w.text for w in line_words if w.text.strip()))

    return "\n".join(output_lines)


def _sort_column(words):
    return sorted(words, key=lambda w: (round(w.bbox[1]) / 10, round(w.bbox[0])))


def _reading_order_text_gutter(words: List[MatchedWord]) -> str:
    """ADR-039 P3-21 (column_gutter_detection): per page, columns from
    vertical whitespace gutters; each column read top-to-bottom with lines
    grouped by y-centre relative to font height; pages in order."""
    from stages.layout_gutters import gutter_breaks, column_of, group_lines_by_centre, spanning_words
    by_page: dict[int, list] = defaultdict(list)
    for w in words:
        if w.text.strip():
            by_page[w.page].append(w)
    out: List[str] = []
    for pg in sorted(by_page):
        pw = by_page[pg]
        breaks = gutter_breaks(pw)
        full_width = spanning_words(pw, breaks)  # header band stays whole (ADR-045)
        cols: dict[int, list] = defaultdict(list)
        for w in pw:
            cid = 0 if id(w) in full_width else column_of((w.bbox[0] + w.bbox[2]) / 2.0, breaks)
            cols[cid].append(w)
        for cid in sorted(cols):
            for line in group_lines_by_centre(cols[cid]):
                out.append(" ".join(w.text for w in line if w.text.strip()))
    return "\n".join(out)
