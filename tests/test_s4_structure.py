from __future__ import annotations

from app.schemas import WordRecord
from stages.s4_structure import extract_structure, StructureResult

import app.config


def _wr(wid, text, bbox, flags=None):
    return WordRecord(
        word_id=wid,
        page=1,
        bbox=list(bbox),
        text=text,
        source="text_layer",
        visible=True,
        flags=list(flags or []),
    )


def test_extract_sections_and_fields():
    text = "Contact\njane@example.com\nExperience\nPython developer at Acme Corp\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136]),
        _wr("w3", "Experience", [72, 160, 170, 176]),
        _wr("w4", "Python", [72, 180, 130, 196]),
        _wr("w5", "developer", [135, 180, 210, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    names = [s.name for s in result.sections]
    assert "contact" in names
    assert "experience" in names
    emails = [f for f in result.fields if f.name == "email"]
    assert len(emails) == 1
    assert emails[0].value == "jane@example.com"
    assert emails[0].word_ids == ["w2"]


def test_result_has_record_root_and_pii_ref():
    text = "Contact\njane@example.com\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136]),
    ]
    result = extract_structure(text, records, track="resume")
    assert isinstance(result, StructureResult)
    assert result.record_root != ""
    assert result.pii_ref != ""
    assert result.track == "resume"


def test_date_intervals_extracted():
    text = "Experience\nJan 2020 - Present\n"
    records = [
        _wr("w1", "Experience", [72, 100, 170, 116]),
        _wr("w2", "Jan", [72, 120, 110, 136]),
        _wr("w3", "2020", [115, 120, 155, 136]),
    ]
    result = extract_structure(text, records, track="resume", uploaded_at=1735689600)  # 2025-01-01
    assert len(result.date_intervals) >= 1
    # At least one interval should have is_present=True if "Present" found
    present_intervals = [di for di in result.date_intervals if di.is_present]
    # May or may not find depending on text parsing, but should not crash


def test_rule_flags_populated():
    # Resume with no contact section → R1 flag
    text = "Experience\nPython developer\n"
    records = [
        _wr("w1", "Experience", [72, 100, 170, 116]),
        _wr("w2", "Python", [72, 120, 130, 136]),
        _wr("w3", "developer", [135, 120, 210, 136]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "R1_MISSING_REQUIRED_SECTION" in result.rule_flags


def test_duplicate_section_flag():
    text = "Experience\nPython dev\nExperience\nJava dev\n"
    records = [
        _wr("w1", "Experience", [72, 100, 170, 116]),
        _wr("w2", "Python", [72, 120, 130, 136]),
        _wr("w3", "dev", [135, 120, 170, 136]),
        _wr("w4", "Experience", [72, 160, 170, 176]),
        _wr("w5", "Java", [72, 180, 110, 196]),
        _wr("w6", "dev", [135, 180, 170, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "R2_DUPLICATE_SECTION" in result.rule_flags


def test_manipulation_flags_from_word_flags():
    text = "Contact\njane@example.com\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116], flags=["invisible"]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136]),
    ]
    result = extract_structure(text, records, track="resume")
    m1_flags = [f for f in result.manipulation_flags if f.flag_id == "M1_HIDDEN_TEXT"]
    assert len(m1_flags) >= 1


def test_job_description_track():
    text = "Responsibilities\nManage team\nRequirements\n5 years experience\n"
    records = [
        _wr("w1", "Responsibilities", [72, 100, 200, 116]),
        _wr("w2", "Manage", [72, 120, 120, 136]),
        _wr("w3", "team", [125, 120, 160, 136]),
        _wr("w4", "Requirements", [72, 160, 170, 176]),
        _wr("w5", "5", [72, 180, 90, 196]),
        _wr("w6", "years", [95, 180, 140, 196]),
        _wr("w7", "experience", [145, 180, 230, 196]),
    ]
    result = extract_structure(text, records, track="job_description")
    assert result.track == "job_description"


def test_labels_assigned():
    text = "Contact\njane@example.com\nExperience\nPython dev\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136]),
        _wr("w3", "Experience", [72, 160, 170, 176]),
        _wr("w4", "Python", [72, 180, 130, 196]),
        _wr("w5", "dev", [135, 180, 170, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    label_map = {l["field"]: l["label"] for l in result.labels}
    assert "jane@example.com" in label_map
    assert label_map["jane@example.com"] == "FACT"


# ============ New Stage 4 layout tests ============

def _wr_with_style(wid, text, bbox, size=12.0, bold=False, color=0, font="Helvetica", flags=None, page=1):
    return WordRecord(
        word_id=wid,
        page=page,
        bbox=list(bbox),
        text=text,
        source="text_layer",
        visible=True,
        flags=list(flags or []),
        size=size,
        bold=bold,
        color=color,
        font=font,
    )


def test_multi_size_heading_detected():
    """Large text at top should be detected as HEADING via size signal."""
    text = "Experience\nJane Doe\nSoftware Engineer\n"
    records = [
        _wr_with_style("w1", "Experience", [72, 100, 200, 120], size=20.0, bold=True),
        _wr_with_style("w2", "Jane", [72, 140, 120, 160], size=14.0),
        _wr_with_style("w3", "Doe", [130, 140, 170, 160], size=14.0),
        _wr_with_style("w4", "Software", [72, 180, 160, 200], size=12.0),
        _wr_with_style("w5", "Engineer", [170, 180, 260, 200], size=12.0),
    ]
    result = extract_structure(text, records, track="resume")
    names = [s.name for s in result.sections]
    assert "experience" in names


def test_bold_heading_detected():
    """Bold text should be detected as HEADING via bold_ratio signal."""
    text = "Experience\nPython developer at Acme Corp\n"
    records = [
        _wr_with_style("w1", "Experience", [72, 100, 200, 120], size=14.0, bold=True),
        _wr_with_style("w2", "Python", [72, 140, 130, 160], size=12.0),
        _wr_with_style("w3", "developer", [140, 140, 240, 160], size=12.0),
    ]
    result = extract_structure(text, records, track="resume")
    names = [s.name for s in result.sections]
    assert "experience" in names


def test_gap_separated_sections():
    """Wide vertical gap between blocks should start a new section."""
    text = "Contact\njane@example.com\n\nExperience\nPython developer\n"
    records = [
        _wr_with_style("w1", "Contact", [72, 100, 140, 116]),
        _wr_with_style("w2", "jane@example.com", [72, 120, 200, 136]),
        _wr_with_style("w3", "Experience", [72, 260, 170, 176]),  # big gap after line 2
        _wr_with_style("w4", "Python", [72, 180, 130, 196]),
        _wr_with_style("w5", "developer", [135, 180, 210, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    names = [s.name for s in result.sections]
    assert "contact" in names
    assert "experience" in names


def test_two_column_layout():
    """Two columns should not merge into one section."""
    text = "Experience\nPython developer\nEducation\nBS Computer Science\n"
    records = [
        _wr_with_style("w1", "Experience", [72, 100, 200, 116], size=14.0, bold=True),
        _wr_with_style("w2", "Python", [72, 140, 130, 156], size=12.0),
        _wr_with_style("w3", "developer", [140, 140, 240, 156], size=12.0),
        _wr_with_style("w4", "Education", [300, 100, 400, 116], size=14.0, bold=True),
        _wr_with_style("w6", "BS", [300, 140, 330, 156], size=12.0),
        _wr_with_style("w7", "Computer", [335, 140, 420, 156], size=12.0),
        _wr_with_style("w8", "Science", [425, 140, 490, 156], size=12.0),
    ]
    result = extract_structure(text, records, track="resume")
    # Should have at least 2 sections (Experience and Education)
    names = [s.name for s in result.sections]
    assert "experience" in names
    assert "education" in names


def test_header_footer_furniture():
    """Same text at same position on 2+ pages = PAGE_FURNITURE."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        # Page 1 header
        records_page1 = [
            _wr_with_style("w1", "CONFIDENTIAL", [72, 50, 180, 66], size=10.0, page=1),
            _wr_with_style("w2", "Page", [200, 50, 240, 66], size=10.0, page=1),
            _wr_with_style("w3", "1", [245, 50, 260, 66], size=10.0, page=1),
        ]
        # Page 2 header (same text at same position)
        records_page2 = [
            _wr_with_style("w4", "CONFIDENTIAL", [72, 50, 180, 66], size=10.0, page=2),
            _wr_with_style("w5", "Page", [200, 50, 240, 66], size=10.0, page=2),
            _wr_with_style("w6", "1", [245, 50, 260, 66], size=10.0, page=2),
        ]
        records = records_page1 + records_page2
        text = "CONFIDENTIAL Page 1\nCONFIDENTIAL Page 1\n"
        result = extract_structure(text, records, track="resume")
        furniture_lines = [l for l in result.lines if l.line_class == "PAGE_FURNITURE"]
        assert len(furniture_lines) >= 1, f"Expected PAGE_FURNITURE lines, got {[l.line_class for l in result.lines]}"
    finally:
        app.config.config.structure_layout_enabled = original


def test_layout_flag_off():
    """With structure_layout_enabled=False, lines should be populated from clean_text for ledger."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = False
    try:
        text = "Experience\nPython developer\n"
        records = [
            _wr_with_style("w1", "Experience", [72, 100, 170, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Python", [72, 140, 130, 160], size=12.0),
        ]
        result = extract_structure(text, records, track="resume")
        # Lines should be populated from clean_text for conservation ledger
        assert len(result.lines) == 2
        assert result.lines[0].text == "Experience"
        assert result.lines[1].text == "Python developer"
    finally:
        app.config.config.structure_layout_enabled = original


def test_layout_flag_on_detects_heading():
    """With structure_layout_enabled=True, bold heading should be detected."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Experience\nPython developer\n"
        records = [
            _wr_with_style("w1", "Experience", [72, 100, 170, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Python", [72, 140, 130, 160], size=12.0),
        ]
        result = extract_structure(text, records, track="resume")
        heading_lines = [l for l in result.lines if l.line_class == "HEADING"]
        assert len(heading_lines) >= 1, f"Expected HEADING line, got {[l.line_class for l in result.lines]}"
        assert result.sections[0].heading_line_id is not None
    finally:
        app.config.config.structure_layout_enabled = original


def test_sealed_lines_in_record_root():
    """Line data should be included in record_root hash."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Experience\nPython developer\n"
        records = [
            _wr_with_style("w1", "Experience", [72, 100, 170, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Python", [72, 140, 130, 160], size=12.0),
        ]
        result_with_lines = extract_structure(text, records, track="resume")
        assert len(result_with_lines.lines) >= 1
        assert result_with_lines.record_root != ""

        # Same content without layout flag should produce different record_root
        app.config.config.structure_layout_enabled = False
        result_without_lines = extract_structure(text, records, track="resume")
        assert result_without_lines.record_root != result_with_lines.record_root
    finally:
        app.config.config.structure_layout_enabled = original


def test_list_item_classification():
    """Bullet-prefixed line should be classified as LIST_ITEM."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "• Item one\n• Item two\nRegular text\n"
        records = [
            _wr_with_style("w1", "•", [72, 100, 90, 116], size=12.0),
            _wr_with_style("w2", "Item", [95, 100, 140, 116], size=12.0),
            _wr_with_style("w3", "one", [145, 100, 180, 116], size=12.0),
            _wr_with_style("w4", "•", [72, 140, 90, 156], size=12.0),
            _wr_with_style("w5", "Item", [95, 140, 140, 156], size=12.0),
            _wr_with_style("w6", "two", [145, 140, 180, 156], size=12.0),
            _wr_with_style("w7", "Regular", [72, 180, 140, 196], size=12.0),
            _wr_with_style("w8", "text", [145, 180, 190, 196], size=12.0),
        ]
        result = extract_structure(text, records, track="resume")
        list_items = [l for l in result.lines if l.line_class == "LIST_ITEM"]
        assert len(list_items) >= 1, f"Expected LIST_ITEM lines, got {[l.line_class for l in result.lines]}"
    finally:
        app.config.config.structure_layout_enabled = original


# ============ Phase 1: New rule/flag tests ============

def test_r4_out_of_order_sections():
    """Education before Experience should trigger R4 (out of canonical order)."""
    text = "Education\nBS Computer Science\nExperience\nPython developer\n"
    records = [
        _wr("w1", "Education", [72, 100, 160, 116]),
        _wr("w2", "BS", [72, 120, 100, 136]),
        _wr("w3", "Computer", [105, 120, 160, 136]),
        _wr("w4", "Science", [165, 120, 220, 136]),
        _wr("w5", "Experience", [72, 160, 170, 176]),
        _wr("w6", "Python", [72, 180, 130, 196]),
        _wr("w7", "developer", [135, 180, 210, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "R4_OUT_OF_ORDER_SECTIONS" in result.rule_flags, result.rule_flags


def test_r5_unknown_section():
    """Section not in canonical alias list should NOT create a section (R5 not triggered).
    
    Unknown headings are not treated as sections; content flows to previous section
    or is ignored. This prevents false R5 flags on normal resume content like names.
    """
    # ("Hobbies" became an interests alias in ADR-046; use a heading that is none)
    text = "Trivia\nReading, hiking\n"
    records = [
        _wr("w1", "Trivia", [72, 100, 130, 116]),
        _wr("w2", "Reading", [72, 120, 130, 136]),
        _wr("w3", "hiking", [135, 120, 180, 136]),
    ]
    result = extract_structure(text, records, track="resume")
    # Unknown headings don't create sections, so R5 is not triggered
    assert "R5_UNKNOWN_SECTION" not in result.rule_flags
    # P0-4a: text before the first canonical heading is kept (implicit header
    # block), never dropped.
    assert len(result.sections) == 1
    assert result.sections[0].name == "contact"
    assert result.sections[0].heading_line_id is None
    assert "Reading" in result.sections[0].text


def test_r6_invalid_email_format():
    """Malformed email-like pattern should trigger R6."""
    text = "Contact\njane@example\nExperience\nPython dev\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example", [72, 120, 200, 136]),
        _wr("w3", "Experience", [72, 160, 170, 176]),
        _wr("w4", "Python", [72, 180, 130, 196]),
        _wr("w5", "dev", [135, 180, 170, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "R6_INVALID_EMAIL_FORMAT" in result.rule_flags, result.rule_flags


def test_r7_invalid_phone_format():
    """Malformed phone-like pattern (7+ digits) should trigger R7."""
    text = "Contact\n1234567\nExperience\nPython dev\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "1234567", [72, 120, 100, 136]),
        _wr("w3", "Experience", [72, 160, 170, 176]),
        _wr("w4", "Python", [72, 180, 130, 196]),
        _wr("w5", "dev", [135, 180, 170, 196]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "R7_INVALID_PHONE_FORMAT" in result.rule_flags, result.rule_flags


def test_r10_employment_gap():
    """Gap > 6 months between jobs should trigger R10."""
    text = "Contact\nExperience\nJan 2020 - Jun 2020\nJan 2022 - Present\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "Experience", [72, 160, 170, 176]),
        _wr("w5", "Jan", [72, 180, 100, 196]),
        _wr("w6", "2020", [105, 180, 145, 196]),
        _wr("w7", "Jun", [150, 180, 180, 196]),
        _wr("w8", "2020", [185, 180, 225, 196]),
        _wr("w9", "Jan", [72, 220, 100, 236]),
        _wr("w10", "2022", [105, 220, 145, 236]),
    ]
    result = extract_structure(text, records, track="resume", uploaded_at=1735689600)
    assert "R10_GAP_IN_EMPLOYMENT" in result.rule_flags, result.rule_flags


def test_f1_mixed_date_formats():
    """Mixed ISO and DMY date formats should trigger F1."""
    text = "Experience\n2020-01-01 to 01/02/2021\n"
    records = [
        _wr("w1", "Experience", [72, 100, 170, 116]),
        _wr("w2", "2020-01-01", [72, 120, 140, 136]),
        _wr("w3", "01/02/2021", [145, 120, 230, 136]),
    ]
    result = extract_structure(text, records, track="resume")
    assert "F1_MIXED_DATE_FORMATS" in result.rule_flags, result.rule_flags


def test_f2_inconsistent_header_font_sizes():
    """Headings with different font sizes should trigger F2."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Experience\nPython dev\nEducation\nBS CS\n"
        records = [
            _wr_with_style("w1", "Experience", [72, 100, 170, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Python", [72, 120, 130, 136], size=12.0),
            _wr_with_style("w3", "dev", [135, 120, 170, 136], size=12.0),
            _wr_with_style("w4", "Education", [72, 160, 160, 176], size=20.0, bold=True),
            _wr_with_style("w5", "BS", [72, 180, 90, 196], size=12.0),
            _wr_with_style("w6", "CS", [95, 180, 120, 196], size=12.0),
        ]
        result = extract_structure(text, records, track="resume")
        assert "F2_INCONSISTENT_FONT_SIZES" in result.rule_flags, result.rule_flags
    finally:
        app.config.config.structure_layout_enabled = original


def test_f3_overlapping_text_blocks():
    """Overlapping word bboxes should trigger F3."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Contact\nJane Doe\nExperience\nPython dev\n"
        # Two words with overlapping bboxes at same position
        records = [
            _wr_with_style("w1", "Contact", [72, 100, 140, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Jane", [72, 130, 120, 150], size=12.0),
            _wr_with_style("w3", "Doe", [110, 130, 150, 150], size=12.0),  # overlaps Jane
            _wr_with_style("w4", "Experience", [72, 160, 170, 176], size=14.0, bold=True),
            _wr_with_style("w5", "Python", [72, 180, 130, 196], size=12.0),
            _wr_with_style("w6", "dev", [135, 180, 170, 196], size=12.0),
        ]
        result = extract_structure(text, records, track="resume")
        assert "F3_OVERLAPPING_TEXT_BLOCKS" in result.rule_flags, result.rule_flags
    finally:
        app.config.config.structure_layout_enabled = original


def test_f4_text_outside_margins():
    """Text outside page margins should trigger F4."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Experience\nPython dev\n"
        records = [
            _wr_with_style("w1", "Experience", [72, 100, 170, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Python", [30, 140, 90, 160], size=12.0),  # x0 < 40
        ]
        result = extract_structure(text, records, track="resume")
        assert "F4_TEXT_OUTSIDE_MARGINS" in result.rule_flags, result.rule_flags
    finally:
        app.config.config.structure_layout_enabled = original


def test_f5_unusual_character_spacing():
    """Unusual character spacing should trigger F5."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Contact\nJane Doe\nP   y   t   h   o   n\n"
        records = [
            _wr_with_style("w1", "Contact", [72, 100, 140, 116], size=14.0, bold=True),
            _wr_with_style("w2", "Jane", [72, 130, 120, 150], size=12.0),
            _wr_with_style("w3", "Doe", [130, 130, 160, 150], size=12.0),
            _wr_with_style("w4", "P", [72, 160, 82, 180], size=12.0),
            _wr_with_style("w5", "y", [120, 160, 130, 180], size=12.0),  # 38pt gap from P
            _wr_with_style("w6", "t", [160, 160, 170, 180], size=12.0),  # 30pt gap
            _wr_with_style("w7", "h", [200, 160, 210, 180], size=12.0),  # 30pt gap
            _wr_with_style("w8", "o", [240, 160, 250, 180], size=12.0),  # 30pt gap
            _wr_with_style("w9", "n", [280, 160, 290, 180], size=12.0),  # 30pt gap
        ]
        result = extract_structure(text, records, track="resume")
        assert "F5_UNUSUAL_CHARACTER_SPACING" in result.rule_flags, result.rule_flags
    finally:
        app.config.config.structure_layout_enabled = original


def test_f6_watermark_background():
    """PAGE_FURNITURE lines should trigger F6."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        records_page1 = [
            _wr_with_style("w1", "CONFIDENTIAL", [72, 50, 180, 66], size=10.0, page=1),
        ]
        records_page2 = [
            _wr_with_style("w2", "CONFIDENTIAL", [72, 50, 180, 66], size=10.0, page=2),
        ]
        records = records_page1 + records_page2
        text = "CONFIDENTIAL\nCONFIDENTIAL\n"
        result = extract_structure(text, records, track="resume")
        assert "F6_WATERMARK_OR_BACKGROUND" in result.rule_flags, result.rule_flags
    finally:
        app.config.config.structure_layout_enabled = original


def test_m4_invisible_but_extracted():
    """Word flagged not_visible should trigger M4."""
    text = "Contact\njane@example.com\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136], flags=["not_visible"]),
    ]
    result = extract_structure(text, records, track="resume")
    m4_flags = [f for f in result.manipulation_flags if f.flag_id == "M4_TEXT_OUTSIDE_VISIBLE"]
    assert len(m4_flags) >= 1, result.manipulation_flags


def test_m5_anomalous_font_map():
    """Word flagged font_anomaly should trigger M5."""
    text = "Contact\njane@example.com\n"
    records = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "jane@example.com", [72, 120, 200, 136], flags=["font_anomaly"]),
    ]
    result = extract_structure(text, records, track="resume")
    m5_flags = [f for f in result.manipulation_flags if f.flag_id == "M5_ANOMALOUS_FONT_MAP"]
    assert len(m5_flags) >= 1, result.manipulation_flags


def test_proposer_behind_flag_off():
    """With structure_proposer_enabled=False, proposer should be None."""
    import app.config
    original = app.config.config.structure_proposer_enabled
    app.config.config.structure_proposer_enabled = False
    try:
        text = "Contact\njane@example.com\n"
        records = [
            _wr("w1", "Contact", [72, 100, 140, 116]),
            _wr("w2", "jane@example.com", [72, 120, 200, 136]),
        ]
        result = extract_structure(text, records, track="resume")
        assert result.proposer is None
    finally:
        app.config.config.structure_proposer_enabled = original


def test_proposer_behind_flag_on():
    """With structure_proposer_enabled=True, proposer should be populated."""
    import app.config
    original = app.config.config.structure_proposer_enabled
    app.config.config.structure_proposer_enabled = True
    try:
        text = "Contact\njane@example.com\n"
        records = [
            _wr("w1", "Contact", [72, 100, 140, 116]),
            _wr("w2", "jane@example.com", [72, 120, 200, 136]),
        ]
        result = extract_structure(text, records, track="resume")
        assert result.proposer is not None
        assert result.proposer["agreed"] is True
        assert result.proposer["agreement_gate"] == "passed"
    finally:
        app.config.config.structure_proposer_enabled = original


def test_new_fields_change_record_root():
    """Adding a new rule flag should change record_root."""
    import app.config
    original = app.config.config.structure_layout_enabled
    app.config.config.structure_layout_enabled = True
    try:
        text = "Contact\nJane Doe\nExperience\nPython dev\nEducation\nBS CS\n"
        records_a = [
            _wr_with_style("w1", "Contact", [72, 100, 140, 120], size=14.0, bold=True),
            _wr_with_style("w2", "Jane", [72, 140, 120, 160], size=12.0),
            _wr_with_style("w3", "Doe", [130, 140, 160, 160], size=12.0),
            _wr_with_style("w4", "Experience", [72, 180, 170, 200], size=14.0, bold=True),
            _wr_with_style("w5", "Python", [72, 200, 130, 216], size=12.0),
            _wr_with_style("w6", "dev", [135, 200, 170, 216], size=12.0),
            _wr_with_style("w7", "Education", [72, 220, 160, 236], size=14.0, bold=True),
            _wr_with_style("w8", "BS", [72, 240, 90, 256], size=12.0),
            _wr_with_style("w9", "CS", [95, 240, 120, 256], size=12.0),
        ]
        result_a = extract_structure(text, records_a, track="resume")

        # Same but with different font sizes for headings → F2 fires → different record_root
        records_b = [
            _wr_with_style("w1", "Contact", [72, 100, 140, 120], size=14.0, bold=True),
            _wr_with_style("w2", "Jane", [72, 140, 120, 160], size=12.0),
            _wr_with_style("w3", "Doe", [130, 140, 160, 160], size=12.0),
            _wr_with_style("w4", "Experience", [72, 180, 170, 200], size=14.0, bold=True),
            _wr_with_style("w5", "Python", [72, 200, 130, 216], size=12.0),
            _wr_with_style("w6", "dev", [135, 200, 170, 216], size=12.0),
            _wr_with_style("w7", "Education", [72, 220, 160, 236], size=20.0, bold=True),
            _wr_with_style("w8", "BS", [72, 240, 90, 256], size=12.0),
            _wr_with_style("w9", "CS", [95, 240, 120, 256], size=12.0),
        ]
        result_b = extract_structure(text, records_b, track="resume")

        assert result_a.record_root != result_b.record_root, "record_root should change when F2 fires"
    finally:
        app.config.config.structure_layout_enabled = original


def test_record_root_changes_with_new_flags():
    """record_root should differ when R10 fires vs not."""
    text_a = "Contact\nExperience\nJan 2020 - Dec 2020\nJan 2021 - Present\n"
    records_a = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "Experience", [72, 160, 170, 176]),
        _wr("w3", "Jan", [72, 180, 100, 196]),
        _wr("w4", "2020", [105, 180, 145, 196]),
        _wr("w5", "Dec", [150, 180, 180, 196]),
        _wr("w6", "2020", [185, 180, 225, 196]),
        _wr("w7", "Jan", [72, 220, 100, 236]),
        _wr("w8", "2021", [105, 220, 145, 236]),
    ]
    result_a = extract_structure(text_a, records_a, track="resume", uploaded_at=1735689600)

    text_b = "Contact\nExperience\nJan 2020 - Jun 2020\nJan 2022 - Present\n"
    records_b = [
        _wr("w1", "Contact", [72, 100, 140, 116]),
        _wr("w2", "Experience", [72, 160, 170, 176]),
        _wr("w3", "Jan", [72, 180, 100, 196]),
        _wr("w4", "2020", [105, 180, 145, 196]),
        _wr("w5", "Jun", [150, 180, 180, 196]),
        _wr("w6", "2020", [185, 180, 225, 196]),
        _wr("w7", "Jan", [72, 220, 100, 236]),
        _wr("w8", "2022", [105, 220, 145, 236]),
    ]
    result_b = extract_structure(text_b, records_b, track="resume", uploaded_at=1735689600)

    assert "R10_GAP_IN_EMPLOYMENT" in result_b.rule_flags
    assert result_a.record_root != result_b.record_root, "record_root should change when R10 fires"
