from __future__ import annotations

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


def classify_text_layer(
    text_words: List[dict],
    ocr_boxes: List[OcrBox],
    ocr_available_pages: set | None = None,
    iou_threshold: float | None = None,
    fuzzy_threshold: int | None = None,
) -> tuple[List[MatchedWord], List[OcrBox]]:
    """3.8 Match text-layer words to OCR boxes by IoU + fuzzy.
    Returns (matched text-layer words, unmatched OCR boxes => OCR_ONLY).
    If ocr_available_pages is given, words on pages where OCR was unavailable
    are trusted (VERIFIED) instead of flagged TEXT_ONLY."""
    if iou_threshold is None:
        iou_threshold = config.iou_threshold
    if fuzzy_threshold is None:
        fuzzy_threshold = config.fuzzy_threshold

    matched: List[MatchedWord] = []
    used_ocr = set()

    for w in text_words:
        bbox = tuple(w["bbox"])  # page pts
        text = w.get("text", "")
        visible = w.get("visible", True)
        flags = list(w.get("flags", []))
        wid = w.get("word_id", "")
        page = w.get("page", 0)
        source = w.get("source", "text_layer")

        best = None
        best_iou = 0.0
        for idx, ob in enumerate(ocr_boxes):
            obbox = tuple(ob.bbox)
            iou = _iou(bbox, obbox)
            if iou >= iou_threshold and iou > best_iou:
                best_iou = iou
                best = (idx, ob.text)

        if best is None:
            if visible:
                if ocr_available_pages is not None and page not in ocr_available_pages:
                    # OCR unavailable for this page — trust text layer
                    classification = VERIFIED
                else:
                    # visible in text layer but OCR did not find it
                    flags.append(TEXT_ONLY)
                    classification = TEXT_ONLY
            else:
                classification = None  # hidden text, already flagged; do not emit as token
            matched.append(
                MatchedWord(
                    wid, page, bbox, text, source, visible, flags, classification,
                    size=w.get("size"),
                    bold=w.get("bold"),
                    color=w.get("color"),
                    font=w.get("font"),
                )
            )
            continue

        idx, obtext = best
        used_ocr.add(idx)
        sim = _fuzzy(text, obtext)
        if sim >= fuzzy_threshold:
            classification = VERIFIED
        else:
            classification = MISMATCH
            flags.append(MISMATCH)
        matched.append(
            MatchedWord(
                wid, page, bbox, text, source, visible, flags, classification,
                size=w.get("size"),
                bold=w.get("bold"),
                color=w.get("color"),
                font=w.get("font"),
            )
        )

    unmatched = [ocr_boxes[i] for i in range(len(ocr_boxes)) if i not in used_ocr]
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

    # Compute weighted score: weight per rule family (not per occurrence)
    # The cap in RULES limits flag emission; weight is the family's total contribution
    for rule_id, count in rule_counts.items():
        rule_entry = RULES.get(rule_id)
        if rule_entry:
            w = float(rule_entry[1])
        else:
            w = float(weights.get(rule_id, weights.get(rule_id.lower(), 1.0)))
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


def build_clean_text(matched: List[MatchedWord], ocr_only: List[OcrBox]) -> str:
    """3.11 clean_text = VERIFIED + CORROBORATED_RENDER + OCR_ONLY words in reading order.
    Sort blocks, split columns by x-gap.
    Excludes MISMATCH, TEXT_ONLY, NOT_VISIBLE (raise findings via excluded_findings)."""
    words = []
    for w in matched:
        if w.classification in (VERIFIED, CORROBORATED_RENDER) and w.visible:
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
        word_columns[id(w)] = col_id
    return word_columns


def _reading_order_text(words: List[MatchedWord]) -> str:
    """3.11 clean_text in column reading order (XY-cut): columns left-to-right,
    lines top-to-bottom within each column, words left-to-right within each line."""
    if not words:
        return ""

    word_columns = _assign_columns(words)
    columns: dict[int, list] = defaultdict(list)
    for w in words:
        columns[word_columns.get(id(w), 0)].append(w)

    output_lines = []
    for col_id in sorted(columns.keys()):
        col_words = columns[col_id]
        # Group into lines by y (rounded to 10pt bucket)
        lines: dict[tuple[int, int], list[str]] = {}
        line_order: list[tuple[int, int]] = []
        for w in col_words:
            if not w.text.strip():
                continue
            key = (w.page, round(w.bbox[1] / 10) * 10)
            if key not in lines:
                lines[key] = []
                line_order.append(key)
            lines[key].append(w)
        line_order.sort()
        for key in line_order:
            line_words = sorted(lines[key], key=lambda w: round(w.bbox[0]))
            output_lines.append(" ".join(w.text for w in line_words if w.text.strip()))

    return "\n".join(output_lines)


def _sort_column(words):
    return sorted(words, key=lambda w: (round(w.bbox[1]) / 10, round(w.bbox[0])))