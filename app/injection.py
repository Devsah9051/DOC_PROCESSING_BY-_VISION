"""Prompt-injection detection, shared by Stage 1 (DOCX parts) and Stage 2 (ADR-046).

Before ADR-046 there were three different pattern lists (config.yaml, s1_intake,
scanner) matched against RAW text, so trivial obfuscation passed:
zero-width splits ("ig\u200bnore"), fullwidth / Cyrillic lookalikes,
letter-spacing ("i g n o r e"), hyphenation ("ignore-all-previous-instructions"),
synonyms ("ignore prior instructions"). And the DOCX lists matched "system:",
which every CV with "Operating system: Linux" contains.

``normalise`` folds all of that away; ``scan`` returns (strong, weak_hits).
Pattern lists live in config.yaml (``injection.strong`` / ``injection.weak``)
and are matched against the NORMALISED text (lower case, single spaces).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Iterable, List, Tuple

# Cyrillic / Greek letters that look Latin -> Latin (after NFKC, before lower())
_CONFUSABLE = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
    "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w", "һ": "h", "ӏ": "l", "ɡ": "g",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C",
    "Т": "T", "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S", "Ү": "Y",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
    "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X", "ο": "o", "ν": "v", "α": "a", "ι": "i",
})
_SPACED = re.compile(r"\b(?:[a-z][ \t._\-*]){2,}[a-z]\b")
_SEPS = re.compile(r"[_\-./*|~+=]+")
_WS = re.compile(r"\s+")
MAX_SCAN_CHARS = 2_000_000


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")[:MAX_SCAN_CHARS])
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")   # zero-width, bidi, tags
    t = t.translate(_CONFUSABLE).lower()
    t = _SPACED.sub(lambda m: re.sub(r"[ \t._\-*]", "", m.group(0)), t)  # "i g n o r e" -> "ignore"
    t = _SEPS.sub(" ", t)
    return _WS.sub(" ", t).strip()


@lru_cache(maxsize=4)
def _compiled(strong: Tuple[str, ...], weak: Tuple[str, ...]):
    return [re.compile(p, re.I) for p in strong], [re.compile(p, re.I) for p in weak]


def _patterns():
    from app.config import config
    inj = config.injection or {}
    return _compiled(tuple(inj.get("strong", []) or []), tuple(inj.get("weak", []) or []))


def scan(text: str) -> Tuple[bool, List[str]]:
    """(strong_hit, weak patterns hit) on one text, after normalisation."""
    strong_rx, weak_rx = _patterns()
    n = normalise(text)
    if not n:
        return False, []
    strong = any(rx.search(n) for rx in strong_rx)
    weak = [rx.pattern for rx in weak_rx if rx.search(n)]
    return strong, weak


def scan_many(texts: Iterable[str]) -> Tuple[bool, List[str]]:
    """Scan each text and the concatenation (a phrase split over words / runs)."""
    texts = [t for t in texts if t]
    strong = False
    weak: List[str] = []
    for t in texts + [" ".join(texts)]:
        s, w = scan(t)
        strong = strong or s
        weak.extend(p for p in w if p not in weak)
    return strong, weak


_XML_BREAK = re.compile(r"</w:p>|<w:br\b[^>]*/?>|<w:tab\b[^>]*/?>|</a:p>|</text:p>", re.I)
_XML_TAG = re.compile(r"<[^>]+>")


def xml_text(xml: str) -> str:
    """Visible-ish text of an OOXML part: tags removed WITHOUT inserting spaces,
    so a phrase split over several <w:r> runs is joined back together."""
    t = _XML_BREAK.sub("\n", xml)
    t = _XML_TAG.sub("", t)
    import html
    return html.unescape(t)


DOCX_PART_CAP = 20 * 1024 * 1024   # bytes read per part (zip-bomb safe)


def scan_docx_parts(zf) -> List[Tuple[str, bool, List[str]]]:
    """[(part, strong, weak_patterns)] for every story / metadata part of an
    OOXML package: body, headers, footers, footnotes, endnotes, comments,
    glossary, docProps (core/app/custom) and customXml. Each part is read with a
    size cap; runs are joined before matching."""
    out = []
    for info in zf.infolist():
        name = info.filename
        low = name.lower()
        if not low.endswith(".xml"):
            continue
        if not (low.startswith(("word/", "docprops/", "customxml/")) and "/_rels/" not in low):
            continue
        if low.startswith("word/") and low.rsplit("/", 1)[-1] in ("styles.xml", "fonttable.xml", "settings.xml",
                                                                   "websettings.xml", "numbering.xml"):
            continue
        if low.startswith("word/theme/"):
            continue
        try:
            with zf.open(info) as fh:
                raw = fh.read(DOCX_PART_CAP)
        except Exception:
            continue
        text = xml_text(raw.decode("utf-8", errors="replace"))
        strong, weak = scan(text)
        if strong or weak:
            out.append((name, strong, weak))
    return out
