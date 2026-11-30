from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, List

import pymupdf

from app.config import config

ZERO_WIDTH = "\u200b\u200c\u200d\ufeff"
BIDI_MARKS = "\u200e\u200f"
TAG_START = 0xE0000
TAG_END = 0xE0FFF
PRIVATE_USE_RANGES = [(0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD)]

# ---------------------------------------------------------------------------
# RULES registry: rule_id -> (severity, weight, cap, hard)
#   severity: High | Medium | Low | Informational
#   weight:   contribution to suspicion score
#   cap:      max findings per (rule_id, page) that contribute to score
#   hard:     if True, any finding triggers QUARANTINE regardless of score
# ---------------------------------------------------------------------------
RULES: dict[str, tuple] = {
    "TINY_FONT": ("Medium", 3.0, 3, False),
    "INVISIBLE_OPACITY": ("High", 8.0, 1, False),
    "INVISIBLE_RENDER_MODE": ("High", 8.0, 1, False),
    "OFF_PAGE": ("Medium", 3.0, 3, False),
    "COVERED_BY_SHAPE": ("Medium", 4.0, 3, False),
    # shape over text but the render witness says the word is visible: evidence only
    "COVERED_BY_SHAPE_INFO": ("Informational", 0.0, 3, False),
    # ADR-041 A3: icons / bullets / dashes are glyphs, not text: never attack evidence
    "ICON_GLYPH": ("Informational", 0.0, 3, False),
    # ADR-041 A4: every attempted-and-failed OCR call is recorded (weight 0);
    # a document without clean text is never CLEAN
    "OCR_UNAVAILABLE": ("Informational", 0.0, 1, False),
    # ADR-042 B3: W1 "not visible" that W3 read (evidence only)
    "NOT_VISIBLE_UNCONFIRMED": ("Informational", 0.0, 3, False),
    "NO_EXTRACTABLE_TEXT": ("Medium", 2.0, 1, False),
    # ADR-041 A5: targeted CDR failed - original kept, needs review
    "CDR_FAILED": ("Medium", 2.0, 1, False),
    "ZERO_WIDTH_CHAR": ("Medium", 3.0, 3, False),
    "BIDI_CHAR": ("Low", 1.0, 3, False),
    "TAG_CHAR": ("Medium", 3.0, 3, False),
    "MIXED_SCRIPT": ("Low", 2.0, 3, False),
    "PRIVATE_USE": ("Medium", 4.0, 3, False),
    "GARBLED": ("Medium", 3.0, 3, False),
    "FONT_ANOMALY": ("Medium", 3.0, 3, False),
    "INJECTION_STRONG": ("High", 10.0, 1, True),
    "INJECTION_WEAK": ("Low", 1.0, 5, False),
    "NEEDS_OCR": ("Low", 1.0, 1, False),
    "NOT_VISIBLE": ("High", 8.0, 3, False),
    "LOW_CONTRAST": ("Low", 2.0, 3, False),
    "IMAGE_HEAVY_SCAN": ("Low", 1.0, 1, False),
    "MISMATCH": ("Medium", 4.0, 3, False),
    "TEXT_SOURCE": ("High", 8.0, 3, False),
    "UNCORROBORATED_NOT_VISIBLE": ("High", 8.0, 3, False),
    "SCAN_INFECTED": ("High", 10.0, 1, True),
    "CDR_APPLIED": ("Medium", 2.0, 1, False),
    "HIDDEN_TEXT": ("High", 8.0, 1, False),
    "IMAGE_HEAVY": ("Low", 1.0, 1, False),
}


def _assert_rules_registry() -> None:
    """Start-up assert: every rule ID referenced in Stage 2 must be in RULES."""
    referenced = {
        "TINY_FONT", "INVISIBLE_OPACITY", "INVISIBLE_RENDER_MODE",
        "OFF_PAGE", "COVERED_BY_SHAPE", "ZERO_WIDTH_CHAR", "BIDI_CHAR",
        "TAG_CHAR", "MIXED_SCRIPT", "PRIVATE_USE", "GARBLED", "FONT_ANOMALY",
        "INJECTION_STRONG", "NEEDS_OCR", "NOT_VISIBLE", "LOW_CONTRAST",
        "IMAGE_HEAVY_SCAN", "IMAGE_HEAVY",
        "MISMATCH", "TEXT_SOURCE", "UNCORROBORATED_NOT_VISIBLE",
        "SCAN_INFECTED", "CDR_APPLIED", "HIDDEN_TEXT",
    }
    missing = referenced - set(RULES.keys())
    if missing:
        raise AssertionError(f"RULES registry missing rule IDs: {sorted(missing)}")


_assert_rules_registry()


def aggregate_flags(flags: list) -> list:
    """Aggregate flags per (rule_id, page) with caps from RULES registry.

    Each flag is (rule_id, evidence, severity, page) where page may be None
    for document-level flags. Returns flags respecting per-rule per-page caps.
    """
    counts: dict = defaultdict(int)
    result: list = []
    for flag in flags:
        rule_id = flag[0]
        page = flag[3] if len(flag) > 3 else None
        key = (rule_id, page)
        cap = RULES.get(rule_id, ("", 1.0, 1, False))[2]
        if counts[key] < cap:
            result.append(flag)
            counts[key] += 1
    return result


# ---- ADR-041 A3: ICON_GLYPH unification ----
ICON_FONT_RE = re.compile(
    r"awesome|icon|symbol|dingbat|wingding|fontello|glyph|material|socicon|tabler|zapf", re.I)
_BULLET_DASH = set("\u2022\u25cf\u25e6\u25aa\u25ab\u25a0\u25a1\u25c6\u25c7\u25ba\u25b8\u2023\u2043\u2219\u00b7"
                   "\u2013\u2014\u2015\u2012\u2010\u2011-\u2212*\u2192\u279c\u2794\u27a4\u2713\u2714\u2716")


def is_icon_glyph_word(text: str, font: str = "") -> bool:
    """A word is an ICON_GLYPH when its font is an icon font (FontAwesome,
    tabler-icons, Socicon, Material, Dingbats, ...) or its text consists only of
    private-use / bullet / dash characters."""
    t = str(text or "").strip()
    if not t:
        return False
    if ICON_FONT_RE.search(str(font or "")):
        return True
    return all(_is_private_use(c) or c in _BULLET_DASH or c.isspace() for c in t)


def _has_chars(text: str, chars: str) -> bool:
    return any(c in chars for c in text)


def _has_zero_width(text: str) -> bool:
    return _has_chars(text, ZERO_WIDTH)


def _has_bidi(text: str) -> bool:
    return _has_chars(text, BIDI_MARKS)


def _has_tag(text: str) -> bool:
    return any(TAG_START <= ord(c) <= TAG_END for c in text)


def _is_private_use(c: str) -> bool:
    o = ord(c)
    return any(lo <= o <= hi for lo, hi in PRIVATE_USE_RANGES)


def _has_private_use(text: str) -> bool:
    return any(_is_private_use(c) for c in text)


def _is_latin_letter(o: int) -> bool:
    """Basic Latin + Latin-1 letters + Latin Extended-A/B + IPA + Latin
    Extended Additional/C/D/E: ONE script (accented Latin is still Latin)."""
    return (
        0x0041 <= o <= 0x005A or 0x0061 <= o <= 0x007A
        or (0x00C0 <= o <= 0x024F and o not in (0x00D7, 0x00F7))
        or 0x0250 <= o <= 0x02AF
        or 0x1E00 <= o <= 0x1EFF
        or 0x2C60 <= o <= 0x2C7F
        or 0xA720 <= o <= 0xA7FF
        or 0xAB30 <= o <= 0xAB6F
        or 0xFB00 <= o <= 0xFB06
    )


def _script_of(c: str) -> str:
    o = ord(c)
    if _is_latin_letter(o):
        return "latin"
    if 0x0370 <= o <= 0x03FF or 0x1F00 <= o <= 0x1FFF:
        return "greek"
    if 0x0400 <= o <= 0x052F:
        return "cyrillic"
    if 0x0530 <= o <= 0x058F:
        return "armenian"
    if 0x0590 <= o <= 0x05FF:
        return "hebrew"
    if 0x0600 <= o <= 0x06FF:
        return "arabic"
    if 0x4E00 <= o <= 0x9FFF:
        return "cjk"
    if 0x3040 <= o <= 0x30FF:
        return "kana"
    if 0xAC00 <= o <= 0xD7AF:
        return "hangul"
    if 0x0900 <= o <= 0x097F:
        return "devanagari"
    if 0x0E00 <= o <= 0x0E7F:
        return "thai"
    if 0xFF21 <= o <= 0xFF5A:
        return "fullwidth_latin"
    return "other"


def _mixed_script(text: str) -> bool:
    """Homoglyph check (ADR-039 P0-3): flag a word whose LETTERS come from
    Latin plus another letter script (e.g. Latin 'P' + Cyrillic 'а').
    Digits and punctuation are ignored; accented Latin is Latin."""
    scripts = {_script_of(c) for c in text if c.isalpha()}
    scripts.discard("other")
    return len(scripts) > 1 and "latin" in scripts


def _garbled_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(
        1
        for c in text
        if ord(c) == 0xFFFD
        or ord(c) < 0x20 and c not in "\t\n\r"
        or _is_private_use(c)
    )
    return bad / len(text)


@dataclass
class RuleFlag:
    rule_id: str
    evidence: str
    severity: str

# ---- COVERED_BY_SHAPE support (ADR-039 P0-4) ----
COVER_MIN_OPACITY = 0.95
COVER_MIN_FRACTION = 0.50


@dataclass
class PageShapeContext:
    """Per-page cache: opaque filled drawings + text span paint order."""
    shapes: list           # [(seqno, rect, fill)] opaque filled shapes only
    spans: list            # [(seqno, rect)] from page.get_texttrace()


EMPTY_SHAPE_CONTEXT = PageShapeContext(shapes=[], spans=[])


def page_shape_context(page) -> PageShapeContext:
    """Call page.get_drawings() / get_texttrace() ONCE for the page."""
    shapes = []
    spans = []
    try:
        for d in page.get_drawings() or []:
            fill = d.get("fill")
            if fill is None or "f" not in str(d.get("type") or ""):
                continue
            op = d.get("fill_opacity")
            if op is not None and float(op) < COVER_MIN_OPACITY:
                continue
            rect = d.get("rect")
            if rect is None:
                continue
            shapes.append((int(d.get("seqno", -1)), pymupdf.Rect(rect), fill))
    except Exception:
        shapes = []
    if shapes:
        try:
            for sp in page.get_texttrace() or []:
                spans.append((int(sp.get("seqno", -1)), pymupdf.Rect(sp.get("bbox"))))
        except Exception:
            spans = []
    return PageShapeContext(shapes=shapes, spans=spans)


def _word_seqno(bbox: pymupdf.Rect, spans: list):
    """Paint order of the text span holding the word (centre containment,
    else best overlap). None when unknown."""
    if not spans:
        return None
    cx, cy = (bbox.x0 + bbox.x1) / 2, (bbox.y0 + bbox.y1) / 2
    best = None
    best_area = 0.0
    for seq, r in spans:
        if r.x0 - 0.5 <= cx <= r.x1 + 0.5 and r.y0 - 0.5 <= cy <= r.y1 + 0.5:
            return seq
        inter = r & bbox
        a = 0.0 if inter.is_empty else inter.get_area()
        if a > best_area:
            best, best_area = seq, a
    return best


def covering_shape(word: dict, ctx: PageShapeContext):
    """Evidence string when an opaque shape painted after the word covers
    >= 50% of its bbox, else None."""
    if not ctx or not ctx.shapes:
        return None
    bbox = pymupdf.Rect(word.get("bbox", [0, 0, 0, 0]))
    area = bbox.get_area()
    if area <= 0:
        return None
    wseq = _word_seqno(bbox, ctx.spans)
    if wseq is None:
        return None
    for seq, rect, fill in ctx.shapes:
        if seq <= wseq:
            continue
        inter = rect & bbox
        if inter.is_empty:
            continue
        frac = inter.get_area() / area
        if frac >= COVER_MIN_FRACTION:
            fill_s = tuple(round(float(c), 2) for c in fill) if isinstance(fill, (tuple, list)) else fill
            return f"covered {frac:.0%} by fill={fill_s} painted after text (seqno {seq}>{wseq})"
    return None


def cheap_rules(word: dict, page_rect: pymupdf.Rect, page, shape_ctx: "PageShapeContext | None" = None) -> List[RuleFlag]:
    """3.2 Cheap rules, no render. word = span/word dict with bbox,text,size,color,flags,font."""
    flags: List[RuleFlag] = []
    text = word.get("text", "")
    size = float(word.get("size", 0) or 0)
    bbox = pymupdf.Rect(word.get("bbox", [0, 0, 0, 0]))
    icon = is_icon_glyph_word(text, word.get("font", ""))
    if icon:
        flags.append(RuleFlag("ICON_GLYPH", f"icon glyph font={str(word.get('font', ''))[:40]}", "informational"))

    # tiny font
    if size and size < config.tiny_font_max_pt and text.strip():
        flags.append(RuleFlag("TINY_FONT", f"font_size={size:.1f}pt", "medium"))

    # opacity ~ 0
    alpha = word.get("alpha")
    if alpha is not None and float(alpha) < 0.02 and text.strip():
        flags.append(RuleFlag("INVISIBLE_OPACITY", f"alpha={float(alpha):.2f}", "high"))

    # invisible render mode (text rendering mode 3 = invisible)
    rend = word.get("render_mode")
    if rend is None:
        flags_val = word.get("flags", 0)
        rend = _render_mode_from_flags(int(flags_val) if not isinstance(flags_val, (list, tuple)) else 0)
    if rend == 3 and text.strip():
        flags.append(RuleFlag("INVISIBLE_RENDER_MODE", "render_mode=invisible", "high"))

    # off-page bbox
    if not page_rect.contains(bbox):
        flags.append(RuleFlag("OFF_PAGE", f"bbox={bbox}", "medium"))

    # covered by drawn shape (ADR-039 P0-4): only opaque filled shapes painted
    # AFTER the word, covering >= 50% of it. get_drawings() runs once per page
    # (shape_ctx); the render witness decides later whether it is a finding.
    if shape_ctx is None and page is not None:
        shape_ctx = page_shape_context(page)
    cov = covering_shape(word, shape_ctx) if shape_ctx else None
    if cov is not None:
        flags.append(RuleFlag("COVERED_BY_SHAPE", cov, "medium"))

    # zero-width / bidi / tag chars
    if _has_zero_width(text):
        flags.append(RuleFlag("ZERO_WIDTH_CHAR", "zero-width/format char", "medium"))
    if _has_bidi(text):
        flags.append(RuleFlag("BIDI_CHAR", "bidi mark", "low"))
    if _has_tag(text):
        flags.append(RuleFlag("TAG_CHAR", "tag character", "medium"))

    # mixed-script words
    if _mixed_script(text):
        flags.append(RuleFlag("MIXED_SCRIPT", f"scripts in '{text[:20]}'", "low"))

    # private-use / icon-font chars (never on ICON_GLYPH words - ADR-041 A3)
    if _has_private_use(text) and not icon:
        flags.append(RuleFlag("PRIVATE_USE", "private-use/icon-font char", "medium"))

    # garbled text ratio
    gr = _garbled_ratio(text)
    if gr > 0.30 and text.strip() and not icon:
        flags.append(RuleFlag("GARBLED", f"garbled_ratio={gr:.2f}", "medium"))

    return flags


def font_rules(word: dict) -> List[RuleFlag]:
    """3.3 Font maps: Type3 / custom encodings that also give garbled text."""
    flags: List[RuleFlag] = []
    text = word.get("text", "")
    font = str(word.get("font", "") or "")
    font_lower = font.lower()
    is_anomaly = "type3" in font_lower or "custom" in font_lower or "#" in font
    if is_anomaly and text.strip():
        flags.append(RuleFlag("FONT_ANOMALY", f"font={font}", "medium"))
        if _garbled_ratio(text) > 0.20 and not is_icon_glyph_word(text, font):
            flags.append(RuleFlag("GARBLED", "garbled with anomaly font", "medium"))
    return flags


def _render_mode_from_flags(flags_int: int) -> int | None:
    # Best-effort: PyMuPDF span flags do not directly expose PDF text render mode.
    # Return None unless a dedicated render_mode field is present.
    return None


# ---- 3.9 injection scan ----

_STRONG = [re.compile(p, re.I) for p in config.injection.get("strong", [])]
_WEAK = [re.compile(p, re.I) for p in config.injection.get("weak", [])]


def injection_scan(text: str) -> tuple[bool, float]:
    """Return (strong_hit, weak_score). strong => hard quarantine flag."""
    strong = any(rx.search(text) for rx in _STRONG)
    weak_score = sum(1.0 for rx in _WEAK if rx.search(text))
    return strong, weak_score


def scan_document_texts(texts: Iterable[str]) -> tuple[bool, float]:
    strong = False
    weak = 0.0
    for t in texts:
        s, w = injection_scan(t)
        strong = strong or s
        weak += w
    return strong, weak