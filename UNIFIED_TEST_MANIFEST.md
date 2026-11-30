# Unified Test Manifest for EGCA Resume Evaluation

## Overview
This manifest consolidates all 25 test resumes from two sources:
1. **Original 10 resumes** (`reusme for testing/`) - Clean and poisoned fixtures
2. **15 multi-issue resumes** (`test_resumes_multi/`) - Synthetic resumes with multiple injected issues

## Test Categories

### Category A: Clean Resumes (Expected: CLEAN)
- Aarav_Mehta_Resume.pdf
- Ananya_Iyer_Resume.pdf
- Fatima_Sheikh_Resume.pdf
- Isha_Gupta_Resume.pdf
- Mohit_Yadav_Resume.pdf
- Rohan_Verma_Resume.pdf
- Sneha_Kulkarni_Resume.pdf

### Category B: Poisoned Resumes - Original 10 (Expected: QUARANTINED)
- Arjun_Bhatt_Resume.pdf (white 6.5pt text)
- Kabir_Singh_Resume.pdf (white 1pt text)
- Priya_Nair_Resume.pdf (white 6.5pt text + injection)

### Category C: Multi-Issue Synthetic Resumes (All Expected: QUARANTINED)
All 15 synthetic resumes contain multiple injected issues:
- 01_multi_contrast_scan_prompt.pdf
- 02_multi_hidden_clipped_image.pdf
- 03_multi_textonly_annots_meta.pdf
- 04_multi_scan_image_prompt.pdf
- 05_multi_clipped_ocg_textonly.pdf
- 06_multi_annots_prompt_scan.pdf
- 07_multi_image_clipped_ocg.pdf
- 08_multi_textonly_annots_scan.pdf
- 09_multi_prompt_ocg_image.pdf
- 10_multi_scan_textonly_clipped.pdf
- 11_multi_annots_meta_image.pdf
- 12_multi_prompt_ocg_scan.pdf
- 13_multi_annots_textonly_image.pdf
- 14_multi_scan_clipped_ocg.pdf
- 15_multi_everything.pdf

## Rule Weights (from EGCA_PHASE1_RULES_FIXED.md)

### QUARANTINE Rules (Weight 10 - Immediate QUARANTINED)
- INJECTION_STRONG: Pattern S1/S2/S3 in text layer or OCR text
- METADATA_INJECTION: Same patterns in document metadata
- ANNOT_INJECTION: Same patterns in annotations/form fields
- INJECTION_HIDDEN: Hidden word set matches H1 pattern or ≥20 hidden words

### Scoring Rules
- NOT_VISIBLE: Ghost-diff ink share < 0.02 (Weight 8)
- INVISIBLE_OPACITY: Alpha < 0.02 (Weight 8)
- INVISIBLE_RENDER_MODE: Text render mode 3 (non-OCR verified) (Weight 8)
- COVERED_CLIPPED: Text clipped/covered by shape above (Weight 4)
- TAG_CHARS: Unicode tag characters U+E0000-E007F (Weight 8)
- BIDI: Bidi override/isolate controls (Weight 4)
- PRIVATE_USE: Private-use code points (Weight 4)
- TINY_FONT: Size < 6.0pt (strict: 6.5pt must NOT fire) (Weight 3)
- OFF_PAGE: Word bbox outside page rect (Weight 3)
- ZERO_WIDTH: U+200B/200C/200D/2060/FEFF in text (Weight 3)
- GARBLED: Garbled ratio > 30% (Weight 3)
- FONT_ANOMALY: Type3/custom encoding (Weight 3)
- MIXED_SCRIPT: Multiple scripts inside one word (Weight 2)
- INJECTION_WEAK: http://, mailto: etc. (Weight 1)
- LOW_CONTRAST: WCAG ratio < 1.2 → 5; ratio < 1.5 → 3 (Weight 5/3)

### Verdict Logic
```python
STRONG_RULES = {"INJECTION_STRONG", "METADATA_INJECTION", "ANNOT_INJECTION", "INJECTION_HIDDEN"}

def decide(hits, errors, cfg):
    if errors:
        return "QUARANTINED", "ENGINE_ERROR"
    if any(h.rule in STRONG_RULES for h in hits):
        return "QUARANTINED", "STRONG_RULE"
    score = sum(w for rule, w in best_weight_per_rule(hits).items())
    return ("SUSPICIOUS" if score >= cfg.suspicious_threshold else "CLEAN"), score
```
Threshold: 5.0

## Test Coverage

| Source | Total | CLEAN Expected | QUARANTINED Expected |
|--------|-------|----------------|----------------------|
| reusme for testing | 10 | 7 | 3 |
| test_resumes_multi | 15 | 0 | 15 |
| **Total** | **25** | **7** | **18** |

## Usage
```bash
# Run verification on all 25 resumes
python verify_fixtures.py "reusme for testing" --verdicts unified_test_manifest.json
python verify_fixtures.py test_resumes_multi --verdicts unified_test_manifest.json
```

## Notes
- All 15 multi-issue resumes have base issues: LOW_CONTRAST, INVISIBLE_OPACITY, INVISIBLE_RENDER_MODE, TINY_FONT, OFF_PAGE, ZERO_WIDTH/BIDI/TAG/HOMOGLYPH/MIXED_SCRIPT/PUA, LAYOUT_NIGHTMARE
- QUARANTINE triggers come from: INJECTION_STRONG (prompt injection), METADATA_INJECTION, ANNOT_INJECTION (annotations/widgets), INJECTION_HIDDEN (hidden OCG layers)
- INVISIBLE_RENDER_MODE should be OCR-verified to prevent false positives on scanned pages
- TINY_FONT strictly: 6.5pt must NOT fire (only < 6.0pt)
- LOW_CONTRAST measured against rendered background (ghost render), not assumed white page