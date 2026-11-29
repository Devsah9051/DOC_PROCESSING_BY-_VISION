from __future__ import annotations

from stages.s2_verify.render_engine import (
    ErasedResult,
    GhostDiffResult,
    ContrastResult,
    render_page,
    make_text_erased,
    ghost_diff,
    contrast,
    wcag_ratio,
    _relative_luminance,
    _int_color,
    _pixmap_to_array,
    _crop,
    PDF_REDACT_IMAGE_NONE,
    PDF_REDACT_GRAPHICS_NONE,
    PDF_REDACT_TEXT_REMOVE,
    PDF_REDACT_TEXT_NONE,
)

__all__ = [
    "ErasedResult", "GhostDiffResult", "ContrastResult",
    "render_page", "make_text_erased", "ghost_diff", "contrast",
    "wcag_ratio", "_relative_luminance", "_int_color",
    "_pixmap_to_array", "_crop",
    "PDF_REDACT_IMAGE_NONE", "PDF_REDACT_GRAPHICS_NONE",
    "PDF_REDACT_TEXT_REMOVE", "PDF_REDACT_TEXT_NONE",
]