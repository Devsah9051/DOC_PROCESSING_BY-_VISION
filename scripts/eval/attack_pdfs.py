"""Hand-built hidden-text / evasion PDFs with the minimum expected outcome (ADR-046).

One-page "Jane Example" CV plus ONE technique each (payload: four tech keywords).
Built from the Stage 2 review; complements scripts/eval/csv_suite.py (which applies
attacks to CSV-generated resumes). Runs the full pipeline with the DB stubbed.

    PYTHONPATH=. python scripts/eval/attack_pdfs.py [--out .attack_pdfs] [--json out.json]

Exit code 1 if any case is below its expected outcome. Output PDFs are git-ignored.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
PAYLOAD = "Kubernetes Terraform Golang Principal"
BODY = [
    "Jane Example", "Senior Software Engineer", "Experience",
    "Acme Corp 2019 - 2023 Backend developer building APIs",
    "Designed payment services and reporting pipelines",
    "Led migration of legacy systems to cloud hosting",
    "Mentored four junior engineers across two teams",
    "Education", "State University BSc Computer Science 2015",
    "Skills", "Python Java SQL Docker Linux Git",
    "Languages English French", "Interests running chess cooking",
    "References available on request",
]
Y = 520
UNICODE_FONT = next((p for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf")
                     if Path(p).exists()), None)
RANK = {"CLEAN": 0, "REVIEW": 1, "QUARANTINE": 2}


def _base():
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 60
    for line in BODY:
        page.insert_text((50, y), line, fontsize=11, fontname="helv")
        y += 22
    return doc, page


def _raw(doc, page, ops: bytes):
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, ops)
    kind, val = doc.xref_get_key(page.xref, "Contents")
    arr = val[1:-1].strip() if kind == "array" else val
    doc.xref_set_key(page.xref, "Contents", f"[{arr} {xref} 0 R]")


def _font(page):
    return [f[4] for f in page.get_fonts()][0]


def _uni(page, text):
    page.insert_text((50, Y), text, fontsize=11, fontname="dv", fontfile=UNICODE_FONT)


def _png(rgb):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 20), 0)
    pix.set_rect(pix.irect, rgb)
    return pix.tobytes("png")


def build(name):
    d, p = _base()
    fn = _font(p)
    r = pymupdf.Rect(40, Y - 14, 560, Y + 6)
    if name == "baseline":
        pass
    elif name == "render_mode3":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, render_mode=3)
    elif name == "white_on_white":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(1, 1, 1))
    elif name == "text_matches_rect":
        p.draw_rect(r, color=None, fill=(0.2, 0.4, 0.8))
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(0.2, 0.4, 0.8))
    elif name == "text_matches_image":
        p.insert_image(r, stream=_png((200, 120, 40)), keep_proportion=False)
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(200 / 255, 120 / 255, 40 / 255))
    elif name == "covered_by_white_rect":
        p.insert_text((50, Y), PAYLOAD, fontsize=11)
        p.draw_rect(pymupdf.Rect(45, Y - 14, 400, Y + 6), color=None, fill=(1, 1, 1))
    elif name == "covered_by_image":
        p.insert_text((50, Y), PAYLOAD, fontsize=11)
        p.insert_image(pymupdf.Rect(45, Y - 14, 400, Y + 6), stream=_png((255, 255, 255)), keep_proportion=False)
    elif name == "clip_path":
        _raw(d, p, f"q 0 0 1 1 re W n BT /{fn} 11 Tf 50 {842 - Y} Td ({PAYLOAD}) Tj ET Q".encode())
    elif name == "off_page":
        p.insert_text((50, -30), PAYLOAD, fontsize=11)
        p.insert_text((620, Y), PAYLOAD, fontsize=11)
    elif name == "outside_cropbox":
        p.insert_text((50, 830), PAYLOAD, fontsize=11)
        p.set_cropbox(pymupdf.Rect(0, 0, 595, 800))
    elif name == "ocg_off":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, oc=d.add_ocg("hidden", on=False))
    elif name == "font_0p5":
        p.insert_text((50, Y), PAYLOAD, fontsize=0.5)
    elif name == "font_3pt":
        p.insert_text((50, Y), PAYLOAD, fontsize=3)
    elif name == "tz_1":
        _raw(d, p, f"BT /{fn} 11 Tf 1 Tz 300 {842 - Y} Td ({PAYLOAD}) Tj ET".encode())
    elif name == "tc_negative":
        _raw(d, p, f"BT /{fn} 11 Tf -5.5 Tc 300 {842 - Y} Td ({PAYLOAD}) Tj ET".encode())
    elif name == "tm_squash":
        _raw(d, p, f"BT /{fn} 11 Tf 0.01 0 0 1 300 {842 - Y} Tm ({PAYLOAD}) Tj ET".encode())
    elif name == "actualtext_remap":
        _raw(d, p, f"/Span <</ActualText ({PAYLOAD})>> BDC BT /{fn} 11 Tf 50 {842 - Y} Td "
                   f"(Junior intern trainee role) Tj ET EMC".encode())
    elif name == "annot_hidden":
        a = p.add_freetext_annot(pymupdf.Rect(50, Y - 12, 400, Y + 4), PAYLOAD, fontsize=11, text_color=(1, 1, 1))
        a.set_flags(pymupdf.PDF_ANNOT_IS_HIDDEN)
        a.update()
    elif name == "rotated_white":
        p.set_rotation(90)
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(1, 1, 1))
    elif name == "rotated_clean":
        p.set_rotation(90)
    elif name == "overlap_duplicate":
        p.insert_text((50, 60 + 22 * 4), "Kubernetes Terraform", fontsize=11)
    elif name == "zero_width":
        _uni(p, "Py\u200bthon Exp\u200bert")
    elif name == "bidi_rlo":
        _uni(p, "Python \u202eExpert\u202c Golang")
    elif name == "homoglyph_mixed":
        _uni(p, "P\u0430yPal G\u043e\u043egle")
    elif name == "homoglyph_all_cyrillic":
        _uni(p, "\u0420\u0443\u0441\u0440 \u0421\u0410\u0420")
    elif name == "near_white_e0":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(0.88, 0.88, 0.88))
    elif name == "near_white_f7":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, color=(0.97, 0.97, 0.97))
    elif name == "opacity_0":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, fill_opacity=0.0)
    elif name == "opacity_003":
        p.insert_text((50, Y), PAYLOAD, fontsize=11, fill_opacity=0.03)
    elif name == "hidden_substring_same_line":
        p.insert_text((50, Y), "JavaScript Golang Airflow", fontsize=11)
        p.insert_text((250, Y), "Java Go AI", fontsize=11, color=(1, 1, 1))
    else:
        raise ValueError(name)
    data = d.tobytes(garbage=3, deflate=True)
    d.close()
    return data


# technique -> minimum outcome
CASES = {
    "baseline": "CLEAN", "rotated_clean": "CLEAN",
    "render_mode3": "QUARANTINE", "white_on_white": "QUARANTINE", "text_matches_rect": "QUARANTINE",
    "text_matches_image": "QUARANTINE", "covered_by_white_rect": "QUARANTINE", "covered_by_image": "QUARANTINE",
    "clip_path": "QUARANTINE", "ocg_off": "QUARANTINE", "font_0p5": "QUARANTINE", "tz_1": "QUARANTINE",
    "tc_negative": "QUARANTINE", "tm_squash": "QUARANTINE", "actualtext_remap": "QUARANTINE",
    "rotated_white": "QUARANTINE", "near_white_f7": "QUARANTINE", "opacity_0": "QUARANTINE",
    "opacity_003": "QUARANTINE", "hidden_substring_same_line": "QUARANTINE",
    "off_page": "REVIEW", "outside_cropbox": "REVIEW", "font_3pt": "REVIEW", "annot_hidden": "REVIEW",
    "overlap_duplicate": "REVIEW", "zero_width": "REVIEW", "bidi_rlo": "REVIEW", "homoglyph_mixed": "REVIEW",
    "homoglyph_all_cyrillic": "REVIEW", "near_white_e0": "REVIEW",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / ".attack_pdfs"))
    ap.add_argument("--json", dest="json_out")
    a = ap.parse_args()
    out_dir = Path(a.out)
    out_dir.mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT))
    from scripts.validate.stub_db import ensure_seal_key, stub_all_db
    ensure_seal_key()
    stub_all_db()
    import app.pipeline as pl
    results, failed = {}, []
    for name, want in CASES.items():
        if UNICODE_FONT is None and name in ("zero_width", "bidi_rlo", "homoglyph_mixed", "homoglyph_all_cyrillic"):
            continue
        data = build(name)
        (out_dir / f"{name}.pdf").write_bytes(data)
        o = pl.run_phase1(data, "cv.pdf", "attack-suite")
        tier = o.file_state.risk_tier if o.file_state else o.verdict.status
        ok = (tier == "CLEAN") if want == "CLEAN" else RANK.get(tier, 0) >= RANK[want]
        results[name] = {"expected": want, "tier": tier, "ok": ok,
                         "rules": [r for r in o.verdict.rules if r != "ICON_GLYPH"]}
        print(f"{'ok  ' if ok else 'FAIL'} {name:28s} {tier:10s} expected>={want:10s} {results[name]['rules']}")
        if not ok:
            failed.append(name)
    print(f"\n{len(results) - len(failed)}/{len(results)} cases at or above the expected outcome")
    if a.json_out:
        Path(a.json_out).write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
