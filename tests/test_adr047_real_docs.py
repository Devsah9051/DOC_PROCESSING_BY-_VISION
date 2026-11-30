"""ADR-047: real-life resumes - image intake, OCR text extraction, segmentation, UI previews."""
from __future__ import annotations

import io
from types import SimpleNamespace as NS

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from app.config import config


def _resume_png(w=1240, h=1754, rotate=False) -> bytes:
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    y = 80
    for line in ("Jane Example", "jane.example@mail.com  (555) 123-4567", "", "EXPERIENCE",
                 "Software Engineer, Acme Corp", "Jan 2019 - Present", "", "EDUCATION", "BSc Computer Science",
                 "State University 2016", "", "SKILLS", "Python, SQL, Docker"):
        d.text((100, y), line, fill="black")
        y += 40
    if rotate:
        img = img.rotate(90, expand=True)
    buf = io.BytesIO()
    img.save(buf, "PNG", dpi=(150, 150))
    return buf.getvalue()


# ---------------- Stage 1 image intake ----------------

def test_image_upload_is_converted_to_a_clean_pdf():
    from stages.s1_image import image_to_pdf
    conv = image_to_pdf(_resume_png(), config.max_pixels, config.max_pages)
    doc = pymupdf.open(stream=conv.pdf_bytes, filetype="pdf")
    assert doc.page_count == 1 and len(doc[0].get_images()) == 1
    assert abs(doc[0].rect.width - 1240 * 72 / 150) < 1          # page size from the image DPI
    assert not any((doc.metadata or {}).get(k) for k in ("author", "creator", "producer", "title"))


def test_image_precheck_and_type_mismatch():
    from stages.s1_precheck import precheck
    assert precheck(_resume_png(), "cv.png", config).outcome is None
    assert precheck(_resume_png(), "cv.png", config).content_type == "image"
    assert precheck(_resume_png(), "cv.pdf", config).reason == "type_mismatch"


def test_image_bomb_tiny_and_exif_rotation():
    from stages.s1_image import ImageIntakeError, image_to_pdf
    buf = io.BytesIO()
    Image.new("L", (30000, 30000)).save(buf, "PNG")
    with pytest.raises(ImageIntakeError) as e:
        image_to_pdf(buf.getvalue(), config.max_pixels, config.max_pages)
    assert e.value.reason == "image_exceeds_max_pixels"
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), "white").save(buf, "PNG")
    with pytest.raises(ImageIntakeError) as e:
        image_to_pdf(buf.getvalue(), config.max_pixels, config.max_pages)
    assert e.value.reason == "image_too_small"
    # a phone photo stored sideways with EXIF orientation 6 is turned upright
    img = Image.new("RGB", (1600, 900), "white")
    exif = img.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    conv = image_to_pdf(buf.getvalue(), config.max_pixels, config.max_pages)
    assert (conv.width_px, conv.height_px) == (900, 1600)


def test_image_resume_runs_end_to_end():
    import app.pipeline as pl
    out = pl.run_phase1(_resume_png(), "resume.png", "u-img-047")
    assert out.verdict.status in ("CLEAN", "REVIEW")
    assert "REJECTED" not in out.verdict.rules


# ---------------- OCR text extraction ----------------

def test_ocr_lines_become_words_with_typography():
    from app.pipeline import _ocr_box_to_words
    from stages.s2_verify.ocr import OcrBox
    ob = OcrBox(page=0, bbox=[100, 50, 300, 62], text="Software Engineer at Acme", confidence=0.9, size=8.6, bold=True)
    words = _ocr_box_to_words(ob, set())
    assert [w.text for w in words] == ["Software", "Engineer", "at", "Acme"]
    assert all(w.size == 8.6 and w.bold and w.ocr_line == words[0].ocr_line for w in words)
    assert words[0].bbox[0] == 100 and words[-1].bbox[2] == pytest.approx(300, abs=0.5)


def test_ocr_typography_marks_heavy_lines_bold():
    import cv2
    from stages.s2_verify.ocr import OcrBox
    from stages.s2_verify.ocr_typography import annotate
    img = np.full((400, 800, 3), 255, np.uint8)
    boxes = []
    for i in range(6):
        y = 40 + i * 50
        cv2.putText(img, "regular body text here", (20, y + 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0),
                    5 if i == 0 else 1)
        boxes.append(OcrBox(page=0, bbox=[10, y, 500, y + 35], text="x", confidence=1.0))
    annotate(boxes, {0: img}, 1.0)
    assert boxes[0].bold is True and not any(b.bold for b in boxes[1:])
    assert boxes[0].size == pytest.approx(35 * 0.72, abs=0.1)


def test_ocr_timeout_scales_with_the_image():
    from stages.s2_verify.ocr_service import ocr_timeout_for
    small = np.zeros((1000, 1000, 3), np.uint8)
    big = np.zeros((4000, 3000, 3), np.uint8)
    assert ocr_timeout_for(small) == config.ocr_timeout
    assert ocr_timeout_for(big) == pytest.approx(config.ocr_timeout * 8, rel=0.01) or \
        ocr_timeout_for(big) == pytest.approx(config.ocr_timeout * 6)


def test_contact_glue_from_ocr():
    from stages.s4_structure import EMAIL_RE, clean_email, phone_spans
    t = "10001\n(555) 432-1000"
    assert [t[a:b] for a, b in phone_spans(t)] == ["(555) 432-1000"]
    assert [clean_email(m.group(0)) for m in EMAIL_RE.finditer("(555)432-1000-jane.doe@mail.com")] == [
        "jane.doe@mail.com"]


# ---------------- segmentation ----------------

def _words(rows):
    """rows: [(text, x0, y, size, bold, ocr_line)] -> word records (one per word)."""
    recs = []
    for i, (t, x0, y, size, bold, ol) in enumerate(rows):
        x = x0
        for j, w in enumerate(t.split()):
            wd = 5.5 * len(w)
            recs.append(NS(word_id=f"w{i}_{j}", page=0, bbox=[x, y, x + wd, y + size], text=w, size=size, bold=bold,
                           color=0, font="Helvetica", source="ocr", visible=True, flags=[], ocr_line=ol))
            x += wd + 3
    return recs


def _sections(rows):
    from stages.s4_structure import extract_structure
    recs = _words(rows)
    res = extract_structure("\n".join(r[0] for r in rows), recs, track="resume", as_of="2026-12-01")
    return res


def test_margin_heading_on_the_body_baseline_is_split_off():
    rows = [("Jane Example", 60, 30, 16, True, "a"),
            ("SUMMARY", 40, 80, 9, True, "b"), ("Analyst with ten years of experience in finance", 160, 80, 9, False, "c"),
            ("in banking and insurance", 160, 94, 9, False, "d"),
            ("SKILLS", 40, 120, 9, True, "e"), ("Python, SQL, Excel, Tableau", 160, 120, 9, False, "f"),
            ("EDUCATION", 40, 150, 9, True, "g"), ("BSc Economics, State University", 160, 150, 9, False, "h")]
    names = [s.name for s in _sections(rows).sections if (s.level or 1) == 1]
    assert {"summary", "skills", "education"} <= set(names)


def test_lowercase_or_list_lines_are_never_style_headings():
    from stages.s4_structure import Line, _has_typography_heading_signal
    cfg = NS(heading_size_ratio=1.2)
    mk = lambda t: Line(text=t, bbox=[0, 0, 100, 12], size_max=14, size_median=14, bold_ratio=1.0, caps_ratio=0.0,
                         x0=0, gap_before=10, page=0, word_ids=[])
    assert not _has_typography_heading_signal(mk("managed client accounts"), 9.0, cfg)
    assert not _has_typography_heading_signal(mk("Python, SQL, Excel"), 9.0, cfg)
    assert _has_typography_heading_signal(mk("Volunteer Work"), 9.0, cfg)


def test_ocr_misread_headings_match_aliases():
    from stages.s4_structure import _canonical_for
    assert _canonical_for("EXPERlENCE") == "experience"
    assert _canonical_for("Educat1on") == "education"
    assert _canonical_for("Educators") is None


def test_job_titles_inside_experience_stay_in_the_section():
    rows = [("Jane Example", 60, 30, 16, True, "a"),
            ("WORK HISTORY", 40, 80, 11, True, "b"),
            ("SENIOR ACCOUNTANT", 40, 100, 11, True, "c"), ("Acme Corp | 01/2019 - Present", 40, 115, 9, False, "d"),
            ("Prepared monthly statements", 50, 130, 9, False, "e"),
            ("STAFF ACCOUNTANT", 40, 160, 11, True, "f"), ("Globex Bank | 03/2016 - 12/2018", 40, 175, 9, False, "g"),
            ("Reconciled accounts", 50, 190, 9, False, "h"),
            ("EDUCATION", 40, 230, 11, True, "i"), ("BSc Accounting", 40, 250, 9, False, "j")]
    res = _sections(rows)
    l1 = [s.name for s in res.sections if (s.level or 1) == 1]
    assert "other" not in l1 and "experience" in l1
    exp = (res.content_tree or {}).get("experience") if isinstance(res.content_tree, dict) else None
    exp = exp if exp is not None else [vars(e) for e in getattr(res.content_tree, "experience", [])]
    assert len(exp) == 2


# ---------------- UI previews ----------------

def test_previews_for_processed_and_none_for_refused():
    from app.previews import render_previews
    d = pymupdf.open()
    d.new_page(width=612, height=792).insert_text((72, 72), "Jane")
    pages = render_previews(d.tobytes(), {"verdict": {"rules": []}})
    assert pages and pages[0]["width_pt"] == 612 and pages[0]["png"][:4] == b"\x89PNG"
    assert render_previews(d.tobytes(), {"verdict": {"rules": ["SCAN_INFECTED"]}}) is None
    img_pages = render_previews(_resume_png(), {"verdict": {"rules": []}})
    assert img_pages and abs(img_pages[0]["width_pt"] - 1240 * 72 / 150) < 1


def test_local_two_column_grid_stays_inside_its_section():
    """A two-column skills grid inside a one-column page: the right-hand items are
    read with the grid (local columns), not after the rest of the page."""
    rows = [("Jane Example", 60, 30, 16, True, "a"),
            ("SUMMARY", 40, 70, 11, True, "b"), ("Analyst with ten years of experience", 40, 85, 9, False, "c"),
            ("SKILLS", 40, 115, 11, True, "d"),
            ("Data Entry", 40, 132, 9, False, "e"), ("Customer Service", 300, 132, 9, False, "f"),
            ("Bookkeeping", 40, 146, 9, False, "g"), ("Payroll", 300, 146, 9, False, "h"),
            ("Scheduling", 40, 160, 9, False, "i"), ("Budgeting", 300, 160, 9, False, "j"),
            ("EXPERIENCE", 40, 190, 11, True, "k"), ("Accountant, Acme Corp", 40, 207, 9, False, "l"),
            ("Jan 2019 - Present", 40, 221, 9, False, "m"), ("Prepared monthly statements for the board", 50, 235, 9, False, "n"),
            ("Reconciled the ledger every quarter end", 50, 249, 9, False, "o"),
            ("EDUCATION", 40, 280, 11, True, "p"), ("BSc Accounting, State University", 40, 297, 9, False, "q")]
    res = _sections(rows)
    skills = next(s for s in res.sections if s.name == "skills")
    for item in ("Customer Service", "Payroll", "Budgeting"):
        assert item in skills.text


def test_name_on_two_stacked_lines():
    rows = [("JESSICA", 40, 30, 22, True, "a"), ("CLAIRE", 40, 56, 22, True, "b"),
            ("jessica@mail.com | (555) 432-1000", 40, 90, 9, False, "c"),
            ("SUMMARY", 40, 120, 11, True, "d"), ("Engineer with broad experience", 40, 136, 9, False, "e")]
    tree = _sections(rows).content_tree
    name = tree["personal"]["name"] if isinstance(tree, dict) else tree.personal.name
    assert name == "JESSICA CLAIRE"
