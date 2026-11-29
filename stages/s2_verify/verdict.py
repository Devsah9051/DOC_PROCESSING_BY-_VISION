from __future__ import annotations

from stages.s2_verify.verdict_engine import (
    MatchedWord,
    classify_text_layer,
    compute_verdict,
    build_clean_text,
    excluded_findings,
    _reading_order_text,
    _sort_column,
    _iou,
    _fuzzy,
    VERIFIED,
    CORROBORATED_RENDER,
    OCR_ONLY,
    MISMATCH,
    TEXT_ONLY,
    NOT_VISIBLE,
    ICON_GLYPH,
)

__all__ = [
    "MatchedWord", "classify_text_layer", "compute_verdict",
    "build_clean_text", "excluded_findings",
    "_reading_order_text", "_sort_column",
    "_iou", "_fuzzy",
    "VERIFIED", "CORROBORATED_RENDER", "OCR_ONLY", "MISMATCH", "TEXT_ONLY",
    "NOT_VISIBLE", "ICON_GLYPH",
]