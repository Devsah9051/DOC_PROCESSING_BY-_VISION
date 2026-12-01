"""DOCX clean text + hidden-run evidence (ADR-041 Phase A2).

Clean text = visible runs of word/document.xml and word/header*.xml, one line
per paragraph (runs of a paragraph are concatenated, as Word renders them).

Excluded from clean text and reported (then injection-scanned like PDF text):
  * runs with w:vanish / w:specVanish / w:webHidden      -> HIDDEN_TEXT   (High)
  * runs coloured white / near-white (all channels>=240) -> LOW_CONTRAST  (Low)
  * runs smaller than tiny_font_max_pt (w:sz half-points < 2 x tiny_font_max_pt)
                                                         -> TINY_FONT     (Medium)
  * comment text (word/comments.xml)                     -> DOCX_COMMENT  (Informational)
ADR-048: effective run properties = document defaults < paragraph style chain
< character style chain < direct run properties (w:basedOn resolved), so text
hidden through a STYLE is caught; textbox paragraphs are read once (they were
read inside their parent paragraph and again on their own, and the VML
mc:Fallback copy a third time); footers are part of the clean text.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from typing import List

from defusedxml import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_PROPS = ("vanish", "specVanish", "webHidden", "color", "sz")
NEAR_WHITE = 240


@dataclass
class DocxText:
    text: str
    hidden: List[dict] = field(default_factory=list)   # {rule_id, severity, text, part}


def _val(el, tag):
    child = el.find(W + tag) if el is not None else None
    if child is None:
        return None
    return child.get(W + "val", "true")


def _on(v) -> bool:
    return v is not None and str(v).lower() not in ("0", "false", "off")


def _near_white(hex_val) -> bool:
    if not hex_val or len(hex_val) != 6:
        return False
    try:
        r, g, b = int(hex_val[0:2], 16), int(hex_val[2:4], 16), int(hex_val[4:6], 16)
    except ValueError:
        return False
    return min(r, g, b) >= NEAR_WHITE


def _walk_skip(el):
    """el and its descendants, without textbox content (read as its own
    paragraphs) or the mc:Fallback duplicate."""
    yield el
    for child in el:
        if child.tag in (W + "txbxContent", MC + "Fallback"):
            continue
        yield from _walk_skip(child)


def _run_text(run) -> str:
    parts = []
    for node in _walk_skip(run):
        if node.tag == W + "t" and node.text:
            parts.append(node.text)
        elif node.tag == W + "tab":
            parts.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            parts.append(" ")
    return "".join(parts)


def _props(rpr) -> dict:
    out = {}
    if rpr is None:
        return out
    for tag in _PROPS:
        v = _val(rpr, tag)
        if v is not None:
            out[tag] = v
    return out


class _Styles:
    """Effective run properties from word/styles.xml (basedOn chains resolved)."""

    def __init__(self, xml: bytes | None):
        self.defaults: dict = {}
        self.styles: dict = {}          # id -> (based_on, rPr props, type)
        if not xml:
            return
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return
        dd = root.find(W + "docDefaults")
        if dd is not None:
            self.defaults = _props(dd.find(W + "rPrDefault/" + W + "rPr"))
        for st in root.iter(W + "style"):
            sid = st.get(W + "styleId")
            if not sid:
                continue
            based = st.find(W + "basedOn")
            self.styles[sid] = (based.get(W + "val") if based is not None else None,
                                _props(st.find(W + "rPr")), st.get(W + "type"))

    def chain(self, sid) -> dict:
        out: dict = {}
        seen = set()
        stack = []
        while sid and sid in self.styles and sid not in seen:   # cycles are ignored
            seen.add(sid)
            stack.append(self.styles[sid][1])
            sid = self.styles[sid][0]
        for props in reversed(stack):
            out.update(props)
        return out

    def effective(self, run, para_style) -> dict:
        props = dict(self.defaults)
        props.update(self.chain(para_style))
        rpr = run.find(W + "rPr")
        if rpr is not None:
            rs = rpr.find(W + "rStyle")
            if rs is not None:
                props.update(self.chain(rs.get(W + "val")))
            props.update(_props(rpr))
        return props


def _classify_props(props: dict, tiny_pt: float):
    if _on(props.get("vanish")) or _on(props.get("specVanish")) or _on(props.get("webHidden")):
        return "HIDDEN_TEXT", "high"
    if _near_white(props.get("color")):
        return "LOW_CONTRAST", "low"
    sz = props.get("sz")
    try:
        if sz is not None and float(sz) < 2.0 * tiny_pt:
            return "TINY_FONT", "medium"
    except ValueError:
        pass
    return None


def _classify_run(run, tiny_pt: float):
    """Direct properties only (kept for callers / tests of the old API)."""
    return _classify_props(_props(run.find(W + "rPr")), tiny_pt)


def _own_runs(p):
    """Runs of THIS paragraph: not those of a nested textbox paragraph (read as
    its own paragraph) and not the VML mc:Fallback copy of a textbox."""
    stack = list(p)
    while stack:
        el = stack.pop(0)
        if el.tag in (W + "p", W + "txbxContent", MC + "Fallback"):
            continue
        if el.tag == W + "r":
            yield el
        stack[0:0] = list(el)


def _in_fallback(root) -> set:
    skip = set()
    for fb in root.iter(MC + "Fallback"):
        for el in fb.iter(W + "p"):
            skip.add(id(el))
    return skip


def _part_paragraphs(xml: bytes, part: str, tiny_pt: float, hidden: list, styles: "_Styles | None" = None) -> List[str]:
    root = ET.fromstring(xml)
    styles = styles or _Styles(None)
    skip = _in_fallback(root)
    lines: List[str] = []
    for p in root.iter(W + "p"):
        if id(p) in skip:
            continue
        ppr = p.find(W + "pPr")
        pstyle = None
        if ppr is not None and ppr.find(W + "pStyle") is not None:
            pstyle = ppr.find(W + "pStyle").get(W + "val")
        visible = []
        for run in _own_runs(p):
            txt = _run_text(run)
            if not txt:
                continue
            cls = _classify_props(styles.effective(run, pstyle), tiny_pt)
            if cls is None:
                visible.append(txt)
            else:
                hidden.append({"rule_id": cls[0], "severity": cls[1], "text": txt, "part": part})
        line = "".join(visible).strip()
        if line:
            lines.append(line)
    return lines


PART_CAP = 50 * 1024 * 1024


def _read_capped(zf, name: str) -> bytes:
    """Read a part with a size cap (zip-bomb safe; the header size is not trusted)."""
    with zf.open(name) as fh:
        data = fh.read(PART_CAP + 1)
    if len(data) > PART_CAP:
        raise ET.ParseError(f"{name} exceeds {PART_CAP} bytes")
    return data


def extract_docx_text(file_bytes: bytes, tiny_font_max_pt: float = 6.0) -> DocxText:
    hidden: list = []
    lines: List[str] = []
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        names = zf.namelist()
        headers = sorted(n for n in names if n.startswith("word/header") and n.endswith(".xml"))
        footers = sorted(n for n in names if n.startswith("word/footer") and n.endswith(".xml"))
        styles = _Styles(_read_capped(zf, "word/styles.xml") if "word/styles.xml" in names else None)
        for part in ["word/document.xml"] + headers + footers:
            if part in names:
                try:
                    lines += _part_paragraphs(_read_capped(zf, part), part, tiny_font_max_pt, hidden, styles)
                except ET.ParseError:
                    continue
        if "word/comments.xml" in names:
            try:
                root = ET.fromstring(_read_capped(zf, "word/comments.xml"))
                for c in root.iter(W + "comment"):
                    txt = " ".join(_run_text(r) for r in c.iter(W + "r")).strip()
                    if txt:
                        hidden.append({"rule_id": "DOCX_COMMENT", "severity": "informational",
                                       "text": txt, "part": "word/comments.xml"})
            except ET.ParseError:
                pass
    return DocxText(text="\n".join(lines), hidden=hidden)
