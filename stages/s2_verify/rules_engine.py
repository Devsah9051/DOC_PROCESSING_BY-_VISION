from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, List

import pymupdf

from app.config import config

ZERO_WIDTH = "\u200b\u200c\u200d\ufeff\u2060\u2061\u2062\u2063\u2064\u180e\u034f"
BIDI_MARKS = "\u200e\u200f\u061c\u202a\u202b\u202c\u2066\u2067\u2068\u2069"
BIDI_OVERRIDES = "\u202d\u202e"   # LRO / RLO: reorder what the reader sees vs the text layer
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
    "BIDI_OVERRIDE": ("Medium", 3.0, 3, False),
    "HOMOGLYPH_WORD": ("Medium", 3.0, 3, False),
    "FORMAT_CHAR_ARTEFACT": ("Informational", 0.0, 3, False),
    "TAG_CHAR": ("Medium", 3.0, 3, False),
    "MIXED_SCRIPT": ("Low", 2.0, 3, False),
    "PRIVATE_USE": ("Medium", 4.0, 3, False),
    "GARBLED": ("Medium", 3.0, 3, False),
    "FONT_ANOMALY": ("Medium", 3.0, 3, False),
    "INJECTION_STRONG": ("High", 10.0, 1, True),
    # one point per DISTINCT weak pattern (capped at 3 in compute_verdict): a single
    # weak phrase ("prompt injection" in a security CV) stays CLEAN, two go to REVIEW
    "INJECTION_WEAK": ("Low", 1.0, 5, False),
    "NEEDS_OCR": ("Low", 1.0, 1, False),
    "NOT_VISIBLE": ("High", 8.0, 3, False),
    "LOW_CONTRAST": ("Low", 2.0, 3, False),
    "IMAGE_HEAVY_SCAN": ("Low", 1.0, 1, False),
    "MISMATCH": ("Medium", 4.0, 3, False),
    # ADR-046: the ID Stage 2 actually emits for a text/OCR disagreement. It was
    # missing, so compute_verdict silently fell back to weight 1.0. It is
    # registered at that measured weight on purpose: OCR misreads on clean CVs
    # (9/60 CSV-suite docs, 17/66 real CVs) would otherwise all go to REVIEW.
    "UNCORROBORATED_TEXT_MISMATCH": ("Low", 1.0, 3, False),
    "TEXT_SOURCE": ("High", 8.0, 3, False),
    "UNCORROBORATED_NOT_VISIBLE": ("High", 8.0, 3, False),
    "SCAN_INFECTED": ("High", 10.0, 1, True),
    "CDR_APPLIED": ("Medium", 2.0, 1, False),
    "HIDDEN_TEXT": ("High", 8.0, 1, False),
    # ADR-046 raw text-layer diff: present in the text layer, never painted
    "CLIPPED_TEXT": ("High", 8.0, 3, False),
    "TEXT_EXTRACTION_FAILED": ("Medium", 3.0, 1, False),
    "ACTUALTEXT_MISMATCH": ("High", 8.0, 3, False),
    "COMPRESSED_TEXT": ("Medium", 4.0, 3, False),
    "UNREADABLE_FONT": ("High", 8.0, 3, False),
    "PAGE_OVERFLOW_CLIPPED": ("Informational", 0.0, 1, False),
    "OVERLAPPING_TEXT": ("Medium", 4.0, 3, False),
    "HIDDEN_ANNOTATION": ("Medium", 3.0, 3, False),
    "HIDDEN_LAYER_TEXT": ("High", 8.0, 3, False),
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


MOJIBAKE_LEADS = set("\u00c2\u00c3\u00e2\u00ef\u00c5\u00bc")


def _zero_width_splits_word(text: str) -> bool:
    """ADR-046: a zero-width / format char BETWEEN two letters or digits splits a
    token so a keyword filter misses it ("Pyt\u200bhon"). A zero-width char at a
    word edge or after punctuation is an encoding artefact (wkhtmltopdf draws the
    third byte of a mis-decoded UTF-8 colon as U+200B in 150/300 public CVs)."""
    t = [c for c in text]
    for i, c in enumerate(t):
        if c in ZERO_WIDTH and 0 < i < len(t) - 1:
            j = i + 1
            while j < len(t) and t[j] in ZERO_WIDTH:
                j += 1
            # UTF-8 read as Latin-1 leaves a lead byte before the zero-width
            # glyph ("multi" + U+00C2 + ZWSP + "million"): an encoding artefact
            if t[i - 1] in MOJIBAKE_LEADS:
                continue
            if j < len(t) and t[i - 1].isalnum() and t[j].isalnum():
                return True
    return False


def strip_format_chars(text: str) -> str:
    """Remove zero-width, bidi and tag characters (they never carry meaning in a CV)."""
    return "".join(c for c in text if c not in ZERO_WIDTH and c not in BIDI_MARKS and c not in BIDI_OVERRIDES
                   and not (TAG_START <= ord(c) <= TAG_END))


def _has_bidi(text: str) -> bool:
    return _has_chars(text, BIDI_MARKS)


def _has_bidi_override(text: str) -> bool:
    return _has_chars(text, BIDI_OVERRIDES)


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


# Cyrillic / Greek letters that render like Latin ones (Unicode TS #39 subset)
LATIN_CONFUSABLES = set(
    "\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u0501\u051b\u051d\u04bb"
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u0406\u0408\u0405\u04ae"
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7"
    "\u03bf\u03bd\u03b1\u03b9"
)


def homoglyph_words(words: list, min_latin_share: float = 0.8) -> list:
    """ADR-046: words written ENTIRELY in Cyrillic/Greek letters that all look
    Latin ("\u0420\u0443\u0441\u0441" for "Pycc"), on a page whose text is otherwise Latin.
    _mixed_script only sees words that MIX scripts. Returns the offending words."""
    latin = other = 0
    for w in words:
        for c in str(w.get("text", "")):
            if c.isalpha():
                if _script_of(c) == "latin":
                    latin += 1
                else:
                    other += 1
    if latin + other == 0 or latin / (latin + other) < min_latin_share:
        return []
    out = []
    for w in words:
        letters = [c for c in str(w.get("text", "")) if c.isalpha()]
        if len(letters) >= 2 and all(c in LATIN_CONFUSABLES for c in letters):
            out.append(w)
    return out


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

COMPRESSED_ADVANCE_EM = 0.12
UNREADABLE_FONT_PT = 3.0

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
    b = word.get("bbox", [0, 0, 0, 0])
    bx0, by0, bx1, by1 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    if bx1 <= bx0 or by1 <= by0:
        return None
    # ADR-046: cheap float prefilter FIRST - the paint-order lookup (Rect
    # intersections against every text span) ran for every word on every page
    # with any filled shape, ~16% of Stage 2 time, though almost no word is
    # under a shape
    hits = [(seq, rect, fill) for seq, rect, fill in ctx.shapes
            if rect.x0 < bx1 and rect.x1 > bx0 and rect.y0 < by1 and rect.y1 > by0]
    if not hits:
        return None
    bbox = pymupdf.Rect(bx0, by0, bx1, by1)
    area = bbox.get_area()
    wseq = _word_seqno(bbox, ctx.spans)
    if wseq is None:
        return None
    for seq, rect, fill in hits:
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
    # ADR-046: under 3 pt no reader can read it (0 of 2,484 public CVs have any);
    # it never reaches clean text and is attack evidence on its own
    if size and size < UNREADABLE_FONT_PT and sum(c.isalnum() for c in text) >= 2:
        flags.append(RuleFlag("UNREADABLE_FONT", f"font_size={size:.1f}pt", "high"))

    # ADR-046: glyphs squeezed onto each other (negative Tc character spacing,
    # Tz horizontal scaling ~1%, a squashed text matrix): the text layer holds a
    # readable word, the page shows a smear. A normal glyph advance is ~0.4-0.6 em.
    letters = sum(1 for c in text if c.isalnum())
    if letters >= 3 and size and not icon:
        adv = (bbox.x1 - bbox.x0) / max(1, len(text.strip()))
        if adv < COMPRESSED_ADVANCE_EM * size:
            flags.append(RuleFlag("COMPRESSED_TEXT", f"advance={adv:.2f}pt at {size:.1f}pt", "medium"))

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
    if _zero_width_splits_word(text):
        flags.append(RuleFlag("ZERO_WIDTH_CHAR", "zero-width/format char inside a word", "medium"))
    elif _has_zero_width(text):
        flags.append(RuleFlag("FORMAT_CHAR_ARTEFACT", "zero-width char at a word edge (encoding artefact)",
                              "informational"))
    if _has_bidi_override(text):
        flags.append(RuleFlag("BIDI_OVERRIDE", "bidi override (LRO/RLO) reorders displayed text", "medium"))
    elif _has_bidi(text):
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

def injection_scan(text: str) -> tuple[bool, float]:
    """Return (strong_hit, weak_score). strong => hard quarantine flag.
    ADR-046: matched on app.injection.normalise(text) (zero-width, lookalike,
    letter-spacing and separator obfuscation folded away)."""
    from app.injection import scan
    strong, weak = scan(text)
    return strong, float(len(weak))


def scan_document_texts(texts: Iterable[str]) -> tuple[bool, float]:
    """(strong, number of DISTINCT weak patterns) over the texts and their concatenation."""
    from app.injection import scan_many
    strong, weak = scan_many(list(texts))
    return strong, float(len(weak))