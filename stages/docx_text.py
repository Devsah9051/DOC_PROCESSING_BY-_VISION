"""DOCX clean text + hidden-run evidence (ADR-041 Phase A2).

Clean text = visible runs of word/document.xml and word/header*.xml, one line
per paragraph (runs of a paragraph are concatenated, as Word renders them).

Excluded from clean text and reported (then injection-scanned like PDF text):
  * runs with w:vanish / w:specVanish / w:webHidden      -> HIDDEN_TEXT   (High)
  * runs coloured white / near-white (all channels>=240) -> LOW_CONTRAST  (Low)
  * runs smaller than tiny_font_max_pt (w:sz half-points < 2 x tiny_font_max_pt)
                                                         -> TINY_FONT     (Medium)
  * comment text (word/comments.xml)                     -> DOCX_COMMENT  (Informational)
Direct run properties only (style inheritance is not resolved).
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from typing import List

from defusedxml import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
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


def _run_text(run) -> str:
    parts = []
    for node in run.iter():
        if node.tag == W + "t" and node.text:
            parts.append(node.text)
        elif node.tag == W + "tab":
            parts.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            parts.append(" ")
    return "".join(parts)


def _classify_run(run, tiny_pt: float):
    rpr = run.find(W + "rPr")
    if rpr is None:
        return None
    if _on(_val(rpr, "vanish")) or _on(_val(rpr, "specVanish")) or _on(_val(rpr, "webHidden")):
        return "HIDDEN_TEXT", "high"
    if _near_white(_val(rpr, "color")):
        return "LOW_CONTRAST", "low"
    sz = _val(rpr, "sz")
    try:
        if sz is not None and float(sz) < 2.0 * tiny_pt:
            return "TINY_FONT", "medium"
    except ValueError:
        pass
    return None


def _part_paragraphs(xml: bytes, part: str, tiny_pt: float, hidden: list) -> List[str]:
    root = ET.fromstring(xml)
    lines: List[str] = []
    for p in root.iter(W + "p"):
        visible = []
        for run in p.iter(W + "r"):
            txt = _run_text(run)
            if not txt:
                continue
            cls = _classify_run(run, tiny_pt)
            if cls is None:
                visible.append(txt)
            else:
                hidden.append({"rule_id": cls[0], "severity": cls[1], "text": txt, "part": part})
        line = "".join(visible).strip()
        if line:
            lines.append(line)
    return lines


def extract_docx_text(file_bytes: bytes, tiny_font_max_pt: float = 6.0) -> DocxText:
    hidden: list = []
    lines: List[str] = []
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        names = zf.namelist()
        headers = sorted(n for n in names if n.startswith("word/header") and n.endswith(".xml"))
        for part in ["word/document.xml"] + headers:
            if part in names:
                try:
                    lines += _part_paragraphs(zf.read(part), part, tiny_font_max_pt, hidden)
                except ET.ParseError:
                    continue
        if "word/comments.xml" in names:
            try:
                root = ET.fromstring(zf.read("word/comments.xml"))
                for c in root.iter(W + "comment"):
                    txt = " ".join(_run_text(r) for r in c.iter(W + "r")).strip()
                    if txt:
                        hidden.append({"rule_id": "DOCX_COMMENT", "severity": "informational",
                                       "text": txt, "part": "word/comments.xml"})
            except ET.ParseError:
                pass
    return DocxText(text="\n".join(lines), hidden=hidden)
