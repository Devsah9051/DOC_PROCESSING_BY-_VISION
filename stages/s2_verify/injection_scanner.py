from __future__ import annotations

from typing import List, Tuple

import pymupdf

from stages.s2_verify.rules_engine import scan_document_texts


def scan_injection_sources(
    doc: pymupdf.Document,
    all_injection_texts: List[str],
) -> Tuple[bool, float]:
    """3.9 Injection scan on metadata, links, annotations + visible text.
    Returns (strong, weak_score)."""
    try:
        meta = doc.metadata or {}
        for v in meta.values():
            if isinstance(v, str):
                all_injection_texts.append(v)
    except Exception:
        pass
    # ADR-046: XMP metadata, bookmark titles and form-field values are read by
    # parsers too and were never scanned
    try:
        xmp = doc.get_xml_metadata() or ""
        if xmp:
            from app.injection import xml_text
            all_injection_texts.append(xml_text(xmp))
    except Exception:
        pass
    try:
        for item in doc.get_toc(simple=True) or []:
            if len(item) > 1 and isinstance(item[1], str):
                all_injection_texts.append(item[1])
    except Exception:
        pass
    for page in doc:
        try:
            for link in page.get_links() or []:
                for v in (link.get("uri"), link.get("text")):
                    if isinstance(v, str):
                        all_injection_texts.append(v)
        except Exception:
            continue
        try:
            for annot in page.annots() or []:
                try:
                    info = annot.info or {}
                    for key in ("content", "title", "subject"):
                        t = info.get(key, "")
                        if isinstance(t, str) and t:
                            all_injection_texts.append(t)
                except Exception:
                    continue
        except Exception:
            continue
        try:
            for widget in page.widgets() or []:
                for v in (widget.field_value, widget.field_label, widget.field_name):
                    if isinstance(v, str) and v:
                        all_injection_texts.append(v)
        except Exception:
            continue

    # Also scan the concatenated text to catch multi-word injection patterns
    # that may be split across individual word tokens
    full_text = " ".join(all_injection_texts)
    strong, weak = scan_document_texts([full_text] + all_injection_texts)
    return strong, weak