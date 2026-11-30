"""Raw text-layer diff (ADR-046): text that a naive parser reads but that is never painted.

Stage 2's normal extraction (``page.get_text`` with PyMuPDF's default flags)
already drops three kinds of text:

  * text outside the page (MediaBox clip)           -> OFF_PAGE
  * text inside a clip path that hides it           -> CLIPPED_TEXT
  * text in an optional-content layer (OCG) that is OFF -> HIDDEN_LAYER_TEXT

Because it is dropped, it never reaches clean_text, so the cheap rules never
see it and the document came out CLEAN. But a naive ATS / LLM parser
(pdftotext, a different library, an OCG-unaware reader) reads it, which is
exactly what keyword stuffing and hidden prompt injection rely on. This module
extracts the RAW layer (no clip, all layers on), diffs it against the normal
extraction, flags the hidden words, and hands their text to the injection scan.
"""
from __future__ import annotations

import re
from typing import List, Tuple

import pymupdf

_ALNUM = re.compile(r"[^\W_]", re.UNICODE)
MIN_HIDDEN_WORDS = 3          # fewer hidden words is noise (a clipped glyph, a bleed)
MAX_EVIDENCE_WORDS = 8
OVERFLOW_SHARE = 0.8          # share of clipped words repeated on a neighbour page

_RAW_FLAGS = (pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_MEDIABOX_CLIP & ~getattr(pymupdf, "TEXT_CLIP", 0))


def _words(page, flags=None, clip=None) -> list:
    kw = {}
    if flags is not None:
        kw["flags"] = flags
    if clip is not None:
        kw["clip"] = clip
    try:
        return [w for w in page.get_text("words", **kw) if _ALNUM.search(w[4] or "")]
    except Exception:
        return []


def _hidden(raw: list, visible: list) -> list:
    """Raw words with no visible counterpart (same text, overlapping box)."""
    vis_by_text: dict = {}
    for w in visible:
        vis_by_text.setdefault(w[4], []).append(pymupdf.Rect(w[:4]))
    out = []
    for w in raw:
        r = pymupdf.Rect(w[:4])
        cands = vis_by_text.get(w[4]) or []
        if any(not (r & v).is_empty or (abs(r.x0 - v.x0) < 1 and abs(r.y0 - v.y0) < 1) for v in cands):
            continue
        # a word partly cut by a clip keeps its visible part under another text;
        # only count it when nothing visible overlaps its box at all
        if any((r & pymupdf.Rect(v[:4])).get_area() > 0.3 * max(r.get_area(), 1e-6) for v in visible):
            continue
        out.append(w)
    return out


def _not_repeated(words: list, neighbour_texts: set) -> list:
    if words and neighbour_texts and sum(w[4] in neighbour_texts for w in words) >= OVERFLOW_SHARE * len(words):
        return []
    return words


def _evidence(words: list) -> str:
    return " ".join(w[4] for w in words[:MAX_EVIDENCE_WORDS])[:120]


def raw_layer_flags(doc: pymupdf.Document, injection_texts: List[str]) -> List[Tuple]:
    """Flags (rule_id, evidence, severity, page) for text present in the PDF
    text layer but not painted. Hidden text is appended to ``injection_texts``."""
    flags: List[Tuple] = []
    visible_by_page = {page.number: _words(page) for page in doc}
    for page in doc:
        pno = page.number
        visible = visible_by_page[pno]
        raw = _words(page, flags=_RAW_FLAGS, clip=pymupdf.INFINITE_RECT())
        hidden = _hidden(raw, visible)
        if not hidden:
            continue
        prect = page.rect
        off = [w for w in hidden if (pymupdf.Rect(w[:4]) & prect).is_empty]
        # words CROSSING the page edge are layout overflow (a table cut at the margin);
        # only words fully inside the page yet unpainted are clipped on purpose
        clipped = [w for w in hidden if prect.contains(pymupdf.Rect(w[:4]))]
        # print-to-PDF overflow: a line clipped at the page edge is repeated, visible,
        # on the neighbouring page. That text is not hidden from a reader.
        neighbour = {w[4] for q in (pno - 1, pno + 1) for w in visible_by_page.get(q, [])}
        off = _not_repeated(off, neighbour)
        clipped = _not_repeated(clipped, neighbour)
        if len(off) >= MIN_HIDDEN_WORDS:
            flags.append(("OFF_PAGE", f"{len(off)} words outside the page: {_evidence(off)}", "medium", pno))
            injection_texts.append(" ".join(w[4] for w in off))
        if len(clipped) >= MIN_HIDDEN_WORDS:
            flags.append(("CLIPPED_TEXT", f"{len(clipped)} words hidden by a clip path: {_evidence(clipped)}",
                          "high", pno))
            injection_texts.append(" ".join(w[4] for w in clipped))
    flags.extend(_ocg_flags(doc, injection_texts))
    flags.extend(_actualtext_flags(doc, injection_texts))
    flags.extend(_overlap_flags(doc, visible_by_page))
    flags.extend(_hidden_annotation_flags(doc, injection_texts))
    return flags


OVERLAP_MIN_WORDS = 2


def _overlap_flags(doc: pymupdf.Document, visible_by_page: dict) -> List[Tuple]:
    """Two DIFFERENT words drawn on (almost) the same box: one hides under the
    other while both are in the text layer (keyword stuffing under a visible
    line). Fake-bold double printing repeats the SAME word and is not counted."""
    flags: List[Tuple] = []
    for pno, words in visible_by_page.items():
        ws = sorted(words, key=lambda w: (w[1], w[0]))
        hits = []
        for i, a in enumerate(ws):
            ax0, ay0, ax1, ay1 = a[0], a[1], a[2], a[3]
            area_a = max(1e-6, (ax1 - ax0) * (ay1 - ay0))
            for b in ws[i + 1:i + 60]:
                if b[1] >= ay1:
                    break
                iw = min(ax1, b[2]) - max(ax0, b[0])
                ih = min(ay1, b[3]) - max(ay0, b[1])
                if iw <= 0 or ih <= 0:
                    continue
                small = min(area_a, max(1e-6, (b[2] - b[0]) * (b[3] - b[1])))
                if iw * ih >= 0.5 * small and _norm_tok(a[4]) != _norm_tok(b[4]):
                    hits.append(b)
        if len(hits) >= OVERLAP_MIN_WORDS:
            flags.append(("OVERLAPPING_TEXT", f"{len(hits)} words drawn over other words: {_evidence(hits)}",
                          "medium", pno))
    return flags


def _hidden_annotation_flags(doc: pymupdf.Document, injection_texts: List[str]) -> List[Tuple]:
    """Annotations marked Hidden / NoView (or fully transparent) that carry text."""
    flags: List[Tuple] = []
    hidden_bits = getattr(pymupdf, "PDF_ANNOT_IS_HIDDEN", 2) | getattr(pymupdf, "PDF_ANNOT_IS_NO_VIEW", 32)
    for page in doc:
        try:
            annots = list(page.annots() or [])
        except Exception:
            continue
        for a in annots:
            try:
                info = a.info or {}
                text = " ".join(str(info.get(k) or "") for k in ("content", "title", "subject")).strip()
                hidden = bool(a.flags & hidden_bits) or (a.opacity is not None and 0 <= a.opacity < 0.05)
            except Exception:
                continue
            if hidden and len(_ALNUM.findall(text)) >= 3:
                flags.append(("HIDDEN_ANNOTATION", f"hidden annotation with text: {text[:80]}", "medium",
                              page.number))
                injection_texts.append(text)
    return flags


ACTUALTEXT_MIN_WORDS = 2


def _norm_tok(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKC", t).lower() if c.isalnum())


def _actualtext_flags(doc: pymupdf.Document, injection_texts: List[str]) -> List[Tuple]:
    """/ActualText replaces the extracted text of a marked-content span: the page
    SHOWS the glyphs, every parser READS the ActualText. Legitimate uses
    (ligatures, hyphenated words in tagged PDFs) change spelling, not words;
    whole words that exist only in the ActualText are a remap (ADR-046)."""
    flag_ignore = getattr(pymupdf, "TEXT_IGNORE_ACTUALTEXT", 0)
    if not flag_ignore:
        return []
    flags: List[Tuple] = []
    for page in doc:
        try:
            shown = [w[4] for w in page.get_text("words", flags=pymupdf.TEXTFLAGS_WORDS | flag_ignore)]
        except Exception:
            continue
        read = [w[4] for w in _words(page)]
        shown_set = {_norm_tok(w) for w in shown}
        shown_joined = "".join(_norm_tok(w) for w in shown)
        only_read = [w for w in read if _norm_tok(w) and _norm_tok(w) not in shown_set
                     and _norm_tok(w) not in shown_joined]   # de-hyphenation joins fragments
        if len(only_read) >= ACTUALTEXT_MIN_WORDS:
            flags.append(("ACTUALTEXT_MISMATCH",
                          f"{len(only_read)} words exist only in /ActualText (not drawn): {_evidence([(0, 0, 0, 0, w) for w in only_read])}",
                          "high", page.number))
            injection_texts.append(" ".join(only_read))
    return flags


def _ocg_flags(doc: pymupdf.Document, injection_texts: List[str]) -> List[Tuple]:
    try:
        ocgs = doc.get_ocgs() or {}
    except Exception:
        return []
    off = [x for x, info in ocgs.items() if not info.get("on", True)]
    if not off:
        return []
    try:
        alt = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
        # switch every layer ON (set_layer(-1, on=...) does not override the /D /OFF list)
        for ui in alt.layer_ui_configs() or []:
            if not ui.get("on"):
                alt.set_layer_ui_config(ui["number"], action=0)
    except Exception:
        return [("HIDDEN_LAYER_TEXT", "optional-content layer OFF (could not be inspected)", "high", None)]
    flags = []
    try:
        for page in doc:
            pno = page.number
            hidden = _hidden(_words(alt[pno]), _words(page))
            if len(hidden) >= MIN_HIDDEN_WORDS:
                flags.append(("HIDDEN_LAYER_TEXT", f"{len(hidden)} words in a hidden layer: {_evidence(hidden)}",
                              "high", pno))
                injection_texts.append(" ".join(w[4] for w in hidden))
    finally:
        alt.close()
    return flags
