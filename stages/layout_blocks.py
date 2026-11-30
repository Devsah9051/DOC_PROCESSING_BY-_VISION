"""Stage 4 layout -> semantics (ADR-043 Phase C).

Layout first (geometry only), semantics second:
  C1 letter-spacing merge: runs of single characters on one baseline with
     near-uniform gaps (<= 1.5 x char width, same size) are read as one word
     ("D I P L O M E S" -> "DIPLOMES"); word_ids are unchanged.
  C2 blocks: lines grouped by vertical gap (> 1.2 x line pitch), indent change,
     style change, column / page boundary. Sealed Block records.
  C3 heading styles per document: the most frequent style of short,
     non-sentence, block-starting lines (never inferred from one line; alias
     matches confirm a style); two levels by style rank; wrapped headings
     (gap < 0.6 x pitch) merged.
  C4 name band: the largest-font line(s) in the top band of the first page ->
     personal.name, never a section.
  C5 sections: canonical label (EN + FR aliases, then contains / fuzzy);
     unknown -> "other" with the original heading kept; level-2 headings and a
     repeated label directly under the same level-1 become CHILD sections.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz

MAX_HEADING_WORDS = 6
FUZZY_MIN = 86


@dataclass
class Block:
    block_id: str
    page: int
    type: str                      # heading | body | list | glyph | furniture
    text: str
    bbox: List[float]
    reading_order: int
    source: str                    # text_layer | ocr | mixed
    word_ids: List[str] = field(default_factory=list)
    line_ids: List[int] = field(default_factory=list)
    style: Tuple = ()

    def record(self) -> dict:
        return {"block_id": self.block_id, "page": self.page, "type": self.type, "text": self.text,
                "bbox": [round(float(v), 1) for v in self.bbox], "reading_order": self.reading_order,
                "source": self.source, "word_ids": list(self.word_ids)}


# ---------------------------------------------------------------- C1
_SINGLE = re.compile(r"^[^\W\d_]$|^[’'\-]$", re.UNICODE)


_PAIR = re.compile(r"^[^\W\d_]{2,5}$", re.UNICODE)  # "OF", "OMP": letters glued by the extractor
GAP_EM = 0.7       # a fragment joins the run when the gap before it is <= 0.7 em
                   # (a word break in a letter-spaced heading is wider)


def _fragment(t: str) -> bool:
    return bool(_SINGLE.match(t) or _PAIR.match(t))


def merge_letter_spacing(lines, by_id: dict) -> int:
    """Rewrite line.text for letter-spaced runs; returns the number of merged runs.

    Joins on a font-size-relative gap (<= 0.7 em), not on the gap relative to
    the previous glyph's width: in "P R O F I L E" the gap after a narrow "I"
    is twice the gap after an "E", and Stage 4 word boxes are proportional
    splits of Stage 2 spans, so glyph widths are not reliable. Short fragments
    the extractor glued together ("OF", "OMP") join a run in which at least
    half the tokens (and >= 3) are single letters (ADR-045: "P R OF I L E",
    "EDUCATI ON", "C OMP E T ENCES" were not merged)."""
    merged = 0
    for ln in lines:
        ws = [by_id[i] for i in ln.word_ids if i in by_id]
        if len(ws) < 3:
            continue
        ws.sort(key=lambda w: w.bbox[0])
        texts = [str(w.text or "").strip() for w in ws]
        if sum(1 for t in texts if _SINGLE.match(t)) < 3:
            continue
        out: List[str] = []
        run: List[int] = []

        def flush():
            nonlocal merged
            singles = sum(1 for i in run if _SINGLE.match(texts[i]))
            letters = sum(1 for i in run for c in texts[i] if c.isalpha())
            if len(run) >= 3 and singles >= 3 and singles >= len(run) - singles and letters >= 3:
                out.append("".join(texts[i] for i in run))
                merged += 1
            else:
                out.extend(ws[i].text for i in run)
            run.clear()

        for i, t in enumerate(texts):
            if _fragment(t):
                if run:
                    p = run[-1]
                    same_size = (getattr(ws[p], "size", None) or 0) == (getattr(ws[i], "size", None) or 0)
                    em = getattr(ws[i], "size", None) or 0.75 * max(1.0, ws[i].bbox[3] - ws[i].bbox[1])
                    gap = ws[i].bbox[0] - ws[p].bbox[2]
                    if same_size and 0 <= gap <= GAP_EM * em:
                        run.append(i)
                        continue
                    flush()
                run.append(i)
            else:
                flush()
                out.append(ws[i].text)
        flush()
        text = " ".join(t for t in out if t)
        if text != ln.text:
            ln.text = text
    return merged


# ---------------------------------------------------------------- styles
def style_of(ln) -> Tuple:
    size = round((ln.size_max or 0.0) * 2) / 2
    bold = bool(ln.bold_ratio is not None and ln.bold_ratio >= 0.6)
    alpha = [c for c in ln.text if c.isalpha()]
    caps = bool(alpha) and sum(c.isupper() for c in alpha) / len(alpha) >= 0.7
    return (size, bold, caps)


def _is_heading_shaped(ln) -> bool:
    t = ln.text.strip()
    if len(t) < 2 or len(t.split()) > MAX_HEADING_WORDS:
        return False
    if t.endswith((".", ",", ";")) or "@" in t or "http" in t.lower() or "www." in t.lower():
        return False
    if sum(c.isdigit() for c in t) > 2 or t[0] in "•-*●◦▪–":
        return False
    # ADR-047: a heading starts with a capital and is not a comma list (OCR
    # lines on scans otherwise turned "managed client accounts" into headings)
    first = next((c for c in t if c.isalpha()), "")
    if not first or not first.isupper() or t.count(",") > 1:
        return False
    return True


# ---------------------------------------------------------------- C2
def build_blocks(lines, by_id: dict, pitch: float) -> List[Block]:
    blocks: List[Block] = []
    cur: Optional[Block] = None
    prev = None
    for i, ln in enumerate(lines):
        st = style_of(ln)
        is_list = bool(re.match(r"^\s*([•\-*●◦▪–]|\d+[.)])\s", ln.text))
        furniture = ln.line_class == "PAGE_FURNITURE"
        new = cur is None or prev is None or ln.page != prev.page or ln.gap_before is None
        if not new:
            gap = ln.gap_before or 0.0
            cw = max(1.0, ((ln.bbox[2] - ln.bbox[0]) / max(1, len(ln.text))) if ln.bbox else 5.0)
            indent = abs((ln.x0 or 0) - (prev.x0 or 0)) > 3 * cw and not is_list
            style_change = (st[0] != style_of(prev)[0]) or (st[1] != style_of(prev)[1])
            new = gap > 1.2 * pitch or indent or style_change or is_list or furniture
        if new:
            srcs = {getattr(by_id.get(w), "source", "text_layer") for w in ln.word_ids if w in by_id}
            cur = Block(block_id=f"b{ln.page}-{len(blocks)}", page=ln.page,
                        type="furniture" if furniture else ("list" if is_list else "body"),
                        text=ln.text, bbox=list(ln.bbox), reading_order=len(blocks),
                        source="ocr" if srcs == {"ocr"} else ("mixed" if len(srcs) > 1 else "text_layer"),
                        word_ids=list(ln.word_ids), line_ids=[i], style=st)
            blocks.append(cur)
        else:
            cur.text += "\n" + ln.text
            cur.word_ids += list(ln.word_ids)
            cur.line_ids.append(i)
            cur.bbox = [min(cur.bbox[0], ln.bbox[0]), min(cur.bbox[1], ln.bbox[1]),
                        max(cur.bbox[2], ln.bbox[2]), max(cur.bbox[3], ln.bbox[3])]
        if not ln.text.strip() or all(not c.isalnum() for c in ln.text):
            cur.type = "glyph" if len(cur.line_ids) == 1 else cur.type
        prev = ln
    return blocks


# ---------------------------------------------------------------- C4
def name_band(lines, canonical_for=None) -> List[int]:
    """Indices of the name line(s): largest font in the top band of the first page."""
    if not lines:
        return []
    first_page = min(ln.page for ln in lines)
    pl = [(i, ln) for i, ln in enumerate(lines) if ln.page == first_page and ln.size_max]
    if not pl:
        return []
    top = min(ln.bbox[1] for _, ln in pl)
    bottom = max(ln.bbox[3] for _, ln in pl)
    band = top + 0.25 * max(1.0, bottom - top)
    biggest = max(ln.size_max for _, ln in pl)
    cand = [(i, ln) for i, ln in pl if ln.bbox[1] <= band and ln.size_max >= biggest - 0.5]
    out = []
    for i, ln in cand:
        if canonical_for is not None and canonical_for(ln.text) is not None:
            continue
        words = ln.text.split()
        if 1 <= len(words) <= 6 and not any(c.isdigit() for c in ln.text) and "@" not in ln.text \
                and any(c.isalpha() for c in ln.text):
            out.append(i)
    return out[:2]


# ---------------------------------------------------------------- C3
def heading_styles(lines, blocks: Sequence[Block], canonical_for, excluded: set) -> Dict[Tuple, int]:
    """{style: level} for this document (level 1 = section, 2 = sub-section)."""
    chars = Counter()
    for ln in lines:
        chars[style_of(ln)] += len(ln.text)
    body = chars.most_common(1)[0][0] if chars else None
    starts = {b.line_ids[0] for b in blocks}
    cands = Counter()
    confirmed = Counter()
    for i in starts:
        ln = lines[i]
        if i in excluded or ln.line_class == "PAGE_FURNITURE" or not _is_heading_shaped(ln):
            continue
        st = style_of(ln)
        if st == body:
            if canonical_for(ln.text):
                confirmed[st] += 1
            continue
        if not (st[1] or st[2] or (body and st[0] > body[0])):
            continue
        cands[st] += 1
        if canonical_for(ln.text):
            confirmed[st] += 1
    usable = [s for s, n in cands.items() if n >= 2 or confirmed[s] >= 1]
    if not usable:
        return {}
    usable.sort(key=lambda s: (confirmed[s] > 0, confirmed[s], cands[s]), reverse=True)
    level1 = usable[0]
    levels = {level1: 1}
    rest = [s for s in usable[1:] if cands[s] >= 2]
    lower = [s for s in rest if (s[0], s[1], s[2]) < (level1[0], level1[1], level1[2]) and s[0] <= level1[0]]
    if lower:
        lower.sort(key=lambda s: (s[0], s[1], s[2]), reverse=True)
        levels[lower[0]] = 2
    for s in rest:  # other alias-confirmed styles are section headings too
        if confirmed[s] and s not in levels:
            levels[s] = 1
    return levels


# ---------------------------------------------------------------- C5
def classify_heading(text: str, aliases: Dict[str, str], canonical_for) -> Tuple[str, str, float]:
    """(canonical label | 'other', detection_method, confidence)."""
    t = text.strip().rstrip(":").strip()
    c = canonical_for(t)
    if c:
        return c, "alias", 1.0
    c = canonical_for(t, allow_contains=True)
    if c:
        return c, "contains", 0.9
    low = t.lower()
    best, score = None, 0.0
    for alias, canon in aliases.items():
        s = fuzz.ratio(low, alias)
        if s > score:
            best, score = canon, s
    if best and score >= FUZZY_MIN:
        return best, "fuzzy", round(score / 100.0, 2)
    return "other", "style", 0.5
