"""Vertical-whitespace gutter column detection (ADR-039 P3-21).

Used by Stage 2 reading order (clean_text) and Stage 4 line building when
config.column_gutter_detection is on (default off, so hashes only change with
the flag on).

A column boundary is the centre of an x-range that
  * lies strictly inside the page's text extent,
  * is at least ``2 x median character width`` wide, and
  * is free of word boxes over a vertical run of at least ``60%`` of the
    page's text height (x-projection of the word boxes),
and that leaves at least ``MIN_SIDE_SHARE`` of the page's characters on each
side (so a right-aligned date "column" is never a phantom text column).
Columns are detected PER PAGE.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Tuple

MIN_EMPTY_SPAN = 0.60      # fraction of text height the gutter must stay empty
MIN_GUTTER_CHARS = 2.0     # gutter width >= this x median char width
MIN_SIDE_SHARE = 0.25      # each side keeps >= 25% of the page's characters
MIN_WORDS = 6


def _box(w) -> Tuple[float, float, float, float, str]:
    b = w.bbox
    return float(b[0]), float(b[1]), float(b[2]), float(b[3]), str(getattr(w, "text", "") or "")


def _median(vals: Sequence[float], default: float) -> float:
    v = sorted(vals)
    return v[len(v) // 2] if v else default


def _longest_empty_run(intervals: List[Tuple[float, float]], lo: float, hi: float) -> float:
    cur = lo
    longest = 0.0
    for a, b in sorted(intervals):
        if a > cur:
            longest = max(longest, a - cur)
        cur = max(cur, b)
    return max(longest, hi - cur)


def gutter_breaks(words: Iterable) -> List[float]:
    """Column boundary x-coordinates for ONE page's words (sorted)."""
    boxes = [b for b in (_box(w) for w in words) if b[2] > b[0] and b[3] > b[1] and b[4].strip()]
    if len(boxes) < MIN_WORDS:
        return []
    xmin = min(b[0] for b in boxes)
    xmax = max(b[2] for b in boxes)
    ymin = min(b[1] for b in boxes)
    ymax = max(b[3] for b in boxes)
    height = ymax - ymin
    if height <= 0 or xmax - xmin <= 0:
        return []
    char_w = _median([(b[2] - b[0]) / max(1, len(b[4])) for b in boxes], 5.0)
    min_width = max(MIN_GUTTER_CHARS * char_w, 4.0)
    total_chars = sum(len(b[4]) for b in boxes) or 1

    # ADR-046: bounded scan - one off-page word with x1 = 2e5 made this loop
    # 200k steps x all boxes (seconds per page). At most 2000 probe columns.
    step = max(1.0, (xmax - xmin) / 2000.0)
    xs: List[float] = []
    empty: List[bool] = []
    x = xmin + step
    while x < xmax:
        ivs = [(b[1], b[3]) for b in boxes if b[0] < x < b[2]]
        xs.append(x)
        empty.append(_longest_empty_run(ivs, ymin, ymax) >= MIN_EMPTY_SPAN * height)
        x += step

    breaks: List[float] = []
    i = 0
    while i < len(xs):
        if not empty[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(xs) and empty[j + 1]:
            j += 1
        x0, x1 = xs[i], xs[j]
        if x1 - x0 + step >= min_width:
            mid = round((x0 + x1) / 2.0, 1)
            left = sum(len(b[4]) for b in boxes if (b[0] + b[2]) / 2 < mid)
            right = total_chars - left
            if left >= MIN_SIDE_SHARE * total_chars and right >= MIN_SIDE_SHARE * total_chars:
                breaks.append(mid)
        i = j + 1
    return sorted(breaks)


SPAN_GAP_CHARS = 1.2       # a gap <= this x median char width is an ordinary word space


def spanning_words(words: Iterable, breaks: Sequence[float]) -> set:
    """ids (``id(w)``) of words on visual lines that run CONTINUOUSLY across a
    column break (a full-width line such as the name/title header band).

    Without this, a full-width header is cut at the gutter and its tail words
    are read as part of the other column (ADR-045). Such lines are kept whole
    and assigned to column 0, so a header band above the columns is read first.
    """
    ws = [w for w in words if str(getattr(w, "text", "") or "").strip()]
    if not breaks or not ws:
        return set()
    boxes = [_box(w) for w in ws]
    char_w = _median([(b[2] - b[0]) / max(1, len(b[4])) for b in boxes], 5.0)
    max_gap = SPAN_GAP_CHARS * char_w
    out: set = set()
    for line in group_lines_by_centre(ws):
        if len(line) < 2:
            continue
        crosses = False
        for a, c in zip(line, line[1:]):
            ac = (a.bbox[0] + a.bbox[2]) / 2.0
            cc = (c.bbox[0] + c.bbox[2]) / 2.0
            # centre-based (gutter columns) or left-edge based (legacy XY-cut columns)
            crosses_break = any(ac < b <= cc or a.bbox[0] < b <= c.bbox[0] for b in breaks)
            if crosses_break and (c.bbox[0] - a.bbox[2]) <= max_gap:
                crosses = True
                break
        if crosses:
            out.update(id(w) for w in line)
    return out


def page_gutter_breaks(words: Iterable) -> Dict[int, List[float]]:
    """{page: [break x, ...]} for a mixed-page word list."""
    by_page: Dict[int, list] = {}
    for w in words:
        by_page.setdefault(int(getattr(w, "page", 1) or 0), []).append(w)
    return {pg: gutter_breaks(ws) for pg, ws in by_page.items()}


def column_of(x_centre: float, breaks: Sequence[float]) -> int:
    return sum(1 for b in breaks if x_centre >= b)


def group_lines_by_centre(words: Iterable) -> List[list]:
    """Group words into visual lines by y-centre, tolerance = 0.5 x the line's
    median word height (not fixed 10pt buckets). Returns lines top-to-bottom,
    each sorted left-to-right."""
    ws = sorted(words, key=lambda w: ((w.bbox[1] + w.bbox[3]) / 2.0, w.bbox[0]))
    lines: List[list] = []
    centres: List[float] = []
    heights: List[List[float]] = []
    for w in ws:
        yc = (w.bbox[1] + w.bbox[3]) / 2.0
        h = max(1.0, w.bbox[3] - w.bbox[1])
        placed = False
        if lines:
            tol = 0.5 * _median(heights[-1], h)
            if abs(yc - centres[-1]) <= tol:
                lines[-1].append(w)
                heights[-1].append(h)
                centres[-1] = sum((x.bbox[1] + x.bbox[3]) / 2.0 for x in lines[-1]) / len(lines[-1])
                placed = True
        if not placed:
            lines.append([w])
            centres.append(yc)
            heights.append([h])
    return [sorted(line, key=lambda w: w.bbox[0]) for line in lines]
