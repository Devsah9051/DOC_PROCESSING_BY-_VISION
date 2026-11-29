from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
import dataclasses
from datetime import date, datetime
from typing import List, Optional, Tuple, Dict, Set

from app.config import config
from app.hash import record_hash
from app.schemas import WordRecord, Section as SchemaSection, Field as SchemaField

# ---------------------------------------------------------------------------
# Section aliases (canonical name -> list of display aliases)
# ---------------------------------------------------------------------------
SECTION_ALIASES: Dict[str, List[str]] = {
    "contact": ["contact", "personal details", "personal information"],
    "summary": ["summary", "professional summary", "profile", "objective", "career objective"],
    "experience": ["experience", "work experience", "employment", "professional experience", "work history",
                   "responsibilities", "missions"],
    "education": ["education", "academic background", "qualifications"],
    "skills": ["skills", "technical skills", "core competencies", "expertise",
               "requirements", "qualifications required"],
    "certifications": ["certifications", "certificates", "licenses"],
    "projects": ["projects", "key projects", "selected projects"],
    "publications": ["publications", "research publications", "papers"],
    "awards": ["awards", "honors", "achievements"],
    "references": ["references", "professional references"],
}

# Additive multilingual (French) aliases - real CV corpus is largely French.
_EXTRA_ALIASES: Dict[str, List[str]] = {
    "contact": ["coordonnées", "coordonnees", "informations personnelles"],
    "summary": ["profil", "profil professionnel", "résumé", "resume", "à propos", "a propos", "objectif"],
    "experience": ["expérience", "experience professionnelle", "expérience professionnelle", "expériences",
                   "expériences professionnelles", "experiences professionnelles", "parcours professionnel",
                   "stages", "stage"],
    "education": ["formation", "formations", "études", "etudes", "diplômes", "diplomes", "cursus",
                  "parcours académique", "parcours academique"],
    "skills": ["compétences", "competences", "compétences techniques", "competences techniques",
               "savoir-faire", "outils"],
    "certifications": ["certificats", "attestations"],
    "projects": ["projets", "projets académiques", "projets academiques", "projets personnels",
                 "réalisations", "realisations"],
    "publications": ["publications scientifiques"],
    "awards": ["distinctions", "prix", "récompenses", "recompenses"],
    "references": ["références", "referencias"],
}
for _canon, _extra in _EXTRA_ALIASES.items():
    SECTION_ALIASES[_canon] = SECTION_ALIASES[_canon] + [a for a in _extra if a not in SECTION_ALIASES[_canon]]

# Reverse lookup: display alias -> canonical section name
_ALIAS_TO_CANONICAL: Dict[str, str] = {}
for canon, aliases in SECTION_ALIASES.items():
    _ALIAS_TO_CANONICAL[canon] = canon
    for a in aliases:
        _ALIAS_TO_CANONICAL[a.lower()] = canon

# ---------------------------------------------------------------------------
# Regex patterns (compiled once at module level)
# ---------------------------------------------------------------------------
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{6,}\d")
MONTH_YEAR_RE = re.compile(r"\b([A-Za-z]+)\s+(\d{4})\b")
URL_RE = re.compile(r"https?://[^\s<>\"]+|www\.[^\s<>\"]+")
LINKEDIN_RE = re.compile(r"linkedin\.com/in/[^\s<>\"]+", re.IGNORECASE)
GITHUB_RE = re.compile(r"github\.com/[^\s<>\"]+", re.IGNORECASE)

# Date range: "Jan 2020 - Jun 2021", "01/2020 to 03/2021", "2021 – 2024", "2019 - Present"
_MONTH = r"(?:jan|feb|f[ée]v|mar|apr|avr|may|mai|jun|juin|jul|juil|aug|ao[ûu]|sep|oct|nov|dec|d[ée]c)[a-zéû]*"
_DATE_ALT = _MONTH + r"\.?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2}|\d{1,2}/\d{4}|(?<![\d/])\d{4}(?!\d|/|-\d{1,2}(?!\d))"
_PRESENT_ALT = r"present|current|now|today|ongoing|aujourd['’]hui|pr[ée]sent|actuel(?:lement)?|en\s+cours"
_RANGE_SEP = r"\s*(?:-|–|—|to|au|à|until)\s*"
RANGE_RE = re.compile(
    r"\b(?P<start>" + _DATE_ALT + r")" + _RANGE_SEP + r"(?P<end>" + _DATE_ALT + r"|(?:" + _PRESENT_ALT + r")\b)",
    re.IGNORECASE,
)
_PRESENT_RE = re.compile(r"^(?:" + _PRESENT_ALT + r")$", re.IGNORECASE)
# Single dates: numeric forms, or a REAL month name (EN+FR) + year - never
# "Engineer 2019", "Windows 2019", "Office 2016" (ADR-038)
DATE_RE = re.compile(
    r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2}|" + _MONTH + r"\.?\s+\d{4})\b",
    re.IGNORECASE,
)
YEAR_MIN = 1950
YEAR_MAX_AHEAD = 6  # year-only values accepted up to as_of year + 6
_YEAR_RANGE_ONLY_RE = re.compile(r"\d{4}\s*[-–—]\s*\d{4}")


def phone_spans(text: str) -> List[Tuple[int, int]]:
    """Spans of real phone numbers: PHONE_RE matches with a leading '+' or at
    least 9 digits - never a bare "YYYY - YYYY" range."""
    out = []
    for m in PHONE_RE.finditer(text):
        cand = m.group(0).strip()
        if _YEAR_RANGE_ONLY_RE.fullmatch(cand):
            continue
        digits = sum(c.isdigit() for c in cand)
        if cand.startswith("+") or digits >= 9:
            out.append((m.start(), m.end()))
    return out


def non_date_spans(text: str) -> List[Tuple[int, int]]:
    """Phone / email / URL spans: nothing inside them is ever a date."""
    spans = phone_spans(text)
    spans += [(m.start(), m.end()) for m in EMAIL_RE.finditer(text)]
    spans += [(m.start(), m.end()) for m in URL_RE.finditer(text)]
    return spans


def _overlaps(a: int, b: int, spans) -> bool:
    return any(a < e and s_ < b for s_, e in spans)


def _year_ok(raw: str, as_of_year: Optional[int]) -> bool:
    raw = raw.strip()
    if not re.fullmatch(r"\d{4}", raw):
        return True
    upper = (as_of_year + YEAR_MAX_AHEAD) if as_of_year else 2100
    return YEAR_MIN <= int(raw) <= upper


def range_matches(text: str, as_of_year: Optional[int] = None, spans=None):
    """RANGE_RE matches that are real date ranges: not inside a phone / email /
    URL span, and year-only sides within YEAR_MIN..as_of+YEAR_MAX_AHEAD."""
    if spans is None:
        spans = non_date_spans(text)
    out = []
    for m in RANGE_RE.finditer(text):
        if _overlaps(m.start(), m.end(), spans):
            continue
        if not _year_ok(m.group("start"), as_of_year):
            continue
        if not _is_present(m.group("end")) and not _year_ok(m.group("end"), as_of_year):
            continue
        out.append(m)
    return out


def _first_range(line: str, as_of_year: Optional[int] = None):
    found = range_matches(line, as_of_year)
    return found[0] if found else None


def _date_formats(text: str, spans=None) -> Set[str]:
    """Date format families present (computed once for R11 and F1)."""
    if spans is None:
        spans = non_date_spans(text)
    formats: Set[str] = set()
    for m in DATE_RE.finditer(text):
        if _overlaps(m.start(), m.end(), spans):
            continue
        raw = m.group(0)
        if re.match(r"\d{4}[/-]", raw):
            formats.add("ISO")
        elif re.match(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", raw):
            formats.add("DMY/MDY")
        else:
            formats.add("MonthYear")
    return formats


def _is_present(raw: str) -> bool:
    return bool(_PRESENT_RE.match(raw.strip()))

# ---------------------------------------------------------------------------
# Rule families (Section 8.4)
# ---------------------------------------------------------------------------
# R1-R11: Resume structure / integrity rules
RULE_R1 = "R1_MISSING_REQUIRED_SECTION"
RULE_R2 = "R2_DUPLICATE_SECTION"
RULE_R3 = "R3_EMPTY_SECTION"
RULE_R4 = "R4_OUT_OF_ORDER_SECTIONS"
RULE_R5 = "R5_UNKNOWN_SECTION"
RULE_R6 = "R6_INVALID_EMAIL_FORMAT"
RULE_R7 = "R7_INVALID_PHONE_FORMAT"
RULE_R8 = "R8_DATE_IN_FUTURE"
RULE_R9 = "R9_END_BEFORE_START"
RULE_R10 = "R10_GAP_IN_EMPLOYMENT"
RULE_R11 = "R11_INCONSISTENT_DATE_FORMAT"

# F1-F6: Formatting / presentation rules
RULE_F1 = "F1_MIXED_DATE_FORMATS"
RULE_F2 = "F2_INCONSISTENT_FONT_SIZES"
RULE_F3 = "F3_OVERLAPPING_TEXT_BLOCKS"
RULE_F4 = "F4_TEXT_OUTSIDE_MARGINS"
RULE_F5 = "F5_UNUSUAL_CHARACTER_SPACING"
RULE_F6 = "F6_WATERMARK_OR_BACKGROUND"

# J1-J3: Job description track rules
RULE_J1 = "J1_MISSING_REQUIREMENTS_SECTION"
RULE_J2 = "J2_MISSING_RESPONSIBILITIES"
RULE_J3 = "J3_VAGUE_QUALIFICATIONS"

# ---------------------------------------------------------------------------
# Expected section order for resumes (Section 8.4 R4)
# ---------------------------------------------------------------------------
SECTION_ORDER: List[str] = [
    "contact", "summary", "objective", "experience", "education",
    "skills", "certifications", "projects", "publications", "awards", "references",
]
SECTION_ORDER_INDEX: Dict[str, int] = {name: i for i, name in enumerate(SECTION_ORDER)}

# Additional patterns for invalid email/phone detection (R6, R7)
LOOSE_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")
LOOSE_PHONE_RE = re.compile(r"\b\d[\d\s().-]{4,}\d\b")

# ---------------------------------------------------------------------------
# Manipulation flags M1-M5 (Section 8.5)
# ---------------------------------------------------------------------------
FLAG_M1 = "M1_HIDDEN_TEXT"
FLAG_M2 = "M2_REMAPPED_GLYPH"
FLAG_M3 = "M3_OVERLAPPING_BBOX"
FLAG_M4 = "M4_TEXT_OUTSIDE_VISIBLE"
FLAG_M5 = "M5_ANOMALOUS_FONT_MAP"

# ---------------------------------------------------------------------------
# Labels (Section 8.4)
# ---------------------------------------------------------------------------
LABEL_CONTRADICTION = "CONTRADICTION"
LABEL_CONFLICT = "CONFLICT"
LABEL_FACT = "FACT"
LABEL_NOT_EVALUATED = "NOT_EVALUATED"

# ---------------------------------------------------------------------------
# WordIndex: O(1) text→word_id lookup with spatial awareness
# ---------------------------------------------------------------------------
class WordIndex:
    """Index word records by normalized text for O(1) lookup.

    P1-12: links are EXACT word matches only (case-insensitive, surrounding
    punctuation ignored). A multi-word needle links only when every part
    matches a word exactly. No substring / "contains" fallback, so a field is
    never linked to an unrelated word.
    """

    _STRIP = ".,;:!?()[]{}<>\"'|•●◦"

    def __init__(self, word_records):
        self._by_text: Dict[str, List[Tuple[str, List[float]]]] = {}
        self._by_id: Dict[str, Tuple[str, List[float]]] = {}
        self._used: Set[str] = set()

        for wr in word_records:
            key = self._key(wr.text)
            if key:
                self._by_text.setdefault(key, []).append((wr.word_id, list(wr.bbox)))
            self._by_id[wr.word_id] = (wr.text, list(wr.bbox))

    @classmethod
    def _key(cls, text: str) -> str:
        return text.strip().strip(cls._STRIP).lower()

    def _first(self, key: str, consume: bool, exclude: Set[str]) -> Tuple[Optional[str], List[float]]:
        for wid, bbox in self._by_text.get(key, []):
            if wid in exclude or (consume and wid in self._used):
                continue
            return wid, bbox
        return None, []

    def _match(self, needle: str, consume: bool) -> Tuple[Optional[str], List[float]]:
        ids, bbox = self._match_all(needle, consume)
        return (ids[0], bbox) if ids else (None, [])

    def _match_all(self, needle: str, consume: bool) -> Tuple[List[str], List[float]]:
        """Exact match; multi-word needles return EVERY matched word id."""
        key = self._key(needle)
        if not key:
            return [], []
        wid, bbox = self._first(key, consume, set())
        if wid is not None:
            if consume:
                self._used.add(wid)
            return [wid], bbox
        parts = [self._key(p) for p in needle.split()]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            return [], []
        picked: List[Tuple[str, List[float]]] = []
        taken: Set[str] = set()
        for part in parts:
            pwid, pbbox = self._first(part, consume, taken)
            if pwid is None:
                return [], []
            picked.append((pwid, pbbox))
            taken.add(pwid)
        if consume:
            self._used.update(taken)
        boxes = [b for _, b in picked if len(b) >= 4]
        union = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                 max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else []
        return [w for w, _ in picked], union

    def find_all(self, needle: str) -> Tuple[List[str], List[float]]:
        """Like find() but returns ALL matched word ids + their union bbox."""
        return self._match_all(needle, consume=True)

    def lookup_all(self, needle: str) -> Tuple[List[str], List[float]]:
        """Like lookup() but returns ALL matched word ids + their union bbox."""
        return self._match_all(needle, consume=False)

    def find(self, needle: str) -> Tuple[Optional[str], List[float]]:
        """Return first unused exact (word_id, bbox) for needle. Marks as used."""
        return self._match(needle, consume=True)

    def lookup(self, needle: str) -> Tuple[Optional[str], List[float]]:
        """Like find() but WITHOUT marking as used."""
        return self._match(needle, consume=False)

    def mark_used(self, word_id: str) -> None:
        self._used.add(word_id)

    def is_used(self, word_id: str) -> bool:
        return word_id in self._used


# ---------------------------------------------------------------------------
# Date parsing with memoization
# ---------------------------------------------------------------------------
_date_cache: Dict[str, Optional[date]] = {}


def _parse_date_cached(value: str) -> Optional[date]:
    """Parse a date string with memoization to avoid re-parsing duplicates."""
    if value in _date_cache:
        return _date_cache[value]
    result = _parse_date_raw(value)
    _date_cache[value] = result
    return result


_FR_MONTHS: Dict[str, int] = {
    "janvier": 1, "janv": 1, "février": 2, "fevrier": 2, "févr": 2, "fevr": 2, "fév": 2, "fev": 2,
    "mars": 3, "avril": 4, "avr": 4, "mai": 5, "juin": 6, "juillet": 7, "juil": 7,
    "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12,
    "decembre": 12, "déc": 12,
}


def _parse_date_raw(value: str) -> Optional[date]:
    v = value.strip().rstrip(".")
    if re.fullmatch(r"\d{4}", v):  # year-only (P1-10)
        try:
            return date(int(v), 1, 1)
        except ValueError:
            return None
    m_my = re.fullmatch(r"(\d{1,2})/(\d{4})", v)
    if m_my:
        try:
            return date(int(m_my.group(2)), int(m_my.group(1)), 1)
        except ValueError:
            return None
    value = re.sub(r"(?i)\bsept\b", "Sep", v.replace(".", ""))
    mfr = re.match(r"(?i)^([a-zéû]+)\s+(\d{4})$", value)
    if mfr and mfr.group(1).lower() in _FR_MONTHS:
        try:
            return date(int(mfr.group(2)), _FR_MONTHS[mfr.group(1).lower()], 1)
        except ValueError:
            return None
    m = MONTH_YEAR_RE.search(value)
    if m:
        try:
            return datetime.strptime(m.group(0), "%B %Y").date()
        except Exception:
            try:
                return datetime.strptime(m.group(0), "%b %Y").date()
            except Exception:
                return None
    for fmt in ("%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except Exception:
            continue
    return None


F3_MIN_OVERLAP = 0.25


def _has_f3_overlap(word_records) -> bool:
    by_line: Dict[Tuple[int, int], List[List[float]]] = {}
    for wr in word_records:
        b = list(getattr(wr, "bbox", []) or [])
        if len(b) < 4:
            continue
        h = max(b[3] - b[1], 1.0)
        key = (getattr(wr, "page", 1), round(((b[1] + b[3]) / 2) / (h / 2)))
        by_line.setdefault(key, []).append(b)
    for boxes in by_line.values():
        boxes.sort(key=lambda b: b[0])
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                b1, b2 = boxes[i], boxes[j]
                if b2[0] >= b1[2]:
                    break
                ox = min(b1[2], b2[2]) - max(b1[0], b2[0])
                oy = min(b1[3], b2[3]) - max(b1[1], b2[1])
                if ox <= 0 or oy <= 0:
                    continue
                smaller = min((b1[2] - b1[0]) * (b1[3] - b1[1]), (b2[2] - b2[0]) * (b2[3] - b2[1]))
                if smaller > 0 and (ox * oy) / smaller >= F3_MIN_OVERLAP:
                    return True
    return False


def _as_word_records(records) -> list:
    """Convert raw OcrBox-like objects (page, bbox, text, confidence; no
    word_id) into WordRecords; everything else passes through unchanged."""
    out = []
    used: Set[str] = set()
    for r in records or []:
        if hasattr(r, "word_id"):
            out.append(r)
            used.add(r.word_id)
            continue
        bbox = [float(v) for v in getattr(r, "bbox", [0, 0, 0, 0])]
        base = f"ocr-{getattr(r, 'page', 0)}-{round(bbox[0])}-{round(bbox[1])}"
        wid, n = base, 1
        while wid in used:
            wid, n = f"{base}-{n}", n + 1
        used.add(wid)
        out.append(WordRecord(word_id=wid, page=int(getattr(r, "page", 0)), bbox=bbox,
                              text=str(getattr(r, "text", "")), source="ocr", visible=True, flags=[]))
    return out


def _union_bbox(a: List[float], b: List[float]) -> List[float]:
    boxes = [x for x in (a, b) if x and len(x) >= 4]
    if not boxes:
        return []
    return [min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes)]


def _parse_iso(value) -> Optional[date]:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Internal Line dataclass for line-level structure detection
# ---------------------------------------------------------------------------
@dataclass
class Line:
    """A line of text with typography metadata."""
    text: str
    bbox: List[float] = field(default_factory=list)
    size_max: Optional[float] = None
    size_median: Optional[float] = None
    bold_ratio: Optional[float] = None
    caps_ratio: Optional[float] = None
    x0: Optional[float] = None
    gap_before: Optional[float] = None
    page: int = 1
    line_class: str = "BODY"  # HEADING | BODY | LIST_ITEM | PAGE_FURNITURE
    word_ids: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Data structures (public API)
# ---------------------------------------------------------------------------
@dataclass
class DateInterval:
    """A date range with start/end and optional 'Present' marker."""
    start: Optional[date] = None
    end: Optional[date] = None
    is_present: bool = False  # True if end is "Present"
    raw_text: str = ""
    word_ids: List[str] = field(default_factory=list)
    bbox: List[float] = field(default_factory=list)


@dataclass
class ManipulationFlag:
    """M1-M5 manipulation flag with evidence."""
    flag_id: str
    rule_id: str
    evidence: str
    severity: str  # High / Medium / Low
    bbox: List[float] = field(default_factory=list)
    word_ids: List[str] = field(default_factory=list)


@dataclass
class StructureResult:
    """Complete Stage 4 output (Section 8.8)."""
    sections: List[SchemaSection]
    fields: List[SchemaField]
    date_intervals: List[DateInterval]
    labels: List[Dict[str, str]]           # [{"field": "...", "label": "FACT"}]
    rule_flags: List[str]                  # R1-R11, F1-F6, J1-J3
    manipulation_flags: List[ManipulationFlag]
    conservation_ledger: List[Dict]        # append-only audit entries
    record_root: str                       # hash of sealed record
    pii_ref: str                           # pointer to PII storage (not the PII itself)
    track: str                             # "resume" or "job_description"
    lines: List[Line] = field(default_factory=list)  # line-level structure (Section 8.8)
    proposer: Optional[Dict] = None          # §8.7 proposer agreement (when structure_proposer_enabled)
    content_tree: Optional[Dict] = None      # §8.9 content tree (when structure_content_tree_enabled)


# ---------------------------------------------------------------------------
# Content Tree dataclasses (§8.9)
# ---------------------------------------------------------------------------
@dataclass
class PersonalInfo:
    """Personal/contact information extracted from the contact section."""
    name: Optional[str] = None
    title: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    links: List[str] = field(default_factory=list)


@dataclass
class SkillCategory:
    """A category of skills with items."""
    category: str
    items: List[str] = field(default_factory=list)


@dataclass
class ExperienceEntry:
    """A single work experience entry."""
    org: Optional[str] = None
    role: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    duration: Optional[str] = None
    technologies: List[str] = field(default_factory=list)
    work: List[str] = field(default_factory=list)
    achievements: List[str] = field(default_factory=list)
    is_present: bool = False


@dataclass
class ProjectEntry:
    """A single project entry."""
    name: Optional[str] = None
    role: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    technologies: List[str] = field(default_factory=list)
    work: List[str] = field(default_factory=list)
    achievements: List[str] = field(default_factory=list)
    links: List[str] = field(default_factory=list)
    is_present: bool = False


@dataclass
class EducationEntry:
    """A single education entry."""
    institution: Optional[str] = None
    degree: Optional[str] = None
    field: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    score: Optional[str] = None


@dataclass
class CertificationEntry:
    """A single certification entry."""
    name: Optional[str] = None
    issuer: Optional[str] = None
    date: Optional[str] = None
    credential_id: Optional[str] = None
    url: Optional[str] = None


@dataclass
class ContentTree:
    """Structured content tree (§8.9). Populated when structure_content_tree_enabled=true."""
    personal: PersonalInfo = field(default_factory=PersonalInfo)
    skills: List[SkillCategory] = field(default_factory=list)
    experience: List[ExperienceEntry] = field(default_factory=list)
    projects: List[ProjectEntry] = field(default_factory=list)
    education: List[EducationEntry] = field(default_factory=list)
    certifications: List[CertificationEntry] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Section detection: line-based with typography + gap cues (Section 8.8)
# ---------------------------------------------------------------------------
def _is_heading_line(line: Line, body_median_size: Optional[float], cfg) -> bool:
    """Decide if a line is a heading using 2-3 signals (never just one).

    Signals:
    1. Alias match (strong)
    2. size_max >= 1.2 * body_median_size (if sizes known)
    3. bold_ratio >= 0.6 (if known)
    4. Caps / Title-case (if known)
    5. Short line (<= 60 chars)
    6. gap_before > gap_ratio * line_pitch (fallback when sizes unknown)

    Returns True if at least 2 signals fire.
    """
    text_l = line.text.strip().lower()
    if not text_l:
        return False

    signals = 0

    # Signal 1: Alias match (strong)
    alias_match = False
    canonical = _ALIAS_TO_CANONICAL.get(text_l)
    if not canonical:
        for alias, canon in _ALIAS_TO_CANONICAL.items():
            if text_l == alias or text_l.startswith(alias + " ") or text_l.startswith(alias + ":"):
                canonical = canon
                alias_match = True
                break
    if canonical:
        signals += 2  # alias match counts double as "strong" signal

    # Signal 2: Size ratio
    if line.size_max is not None and body_median_size is not None and body_median_size > 0:
        if line.size_max >= cfg.heading_size_ratio * body_median_size:
            signals += 1

    # Signal 3: Bold ratio
    if line.bold_ratio is not None and line.bold_ratio >= 0.6:
        signals += 1

    # Signal 4: Caps / Title-case
    text_stripped = line.text.strip()
    if text_stripped:
        alpha_chars = [c for c in text_stripped if c.isalpha()]
        if alpha_chars:
            caps_count = sum(1 for c in alpha_chars if c.isupper())
            caps_ratio_line = caps_count / len(alpha_chars)
            if caps_ratio_line >= 0.7 or text_stripped == text_stripped.title():
                signals += 1
                line.caps_ratio = caps_ratio_line

    # Signal 5: Short line (<= 60 chars)
    if len(text_stripped) <= 60:
        signals += 1

    # Signal 6: Gap before > gap_ratio * line_pitch (fallback)
    if line.gap_before is not None and line.size_max is None and line.bold_ratio is None:
        # Gap is the fallback when size/bold are None (OCR)
        line_pitch = cfg.gap_ratio * 12.0  # default ~12pt line pitch
        if line.gap_before > line_pitch * cfg.gap_ratio:
            signals += 1

    strong_cue = bool(canonical) or (
        line.size_max is not None and body_median_size is not None and body_median_size > 0
        and line.size_max >= cfg.heading_size_ratio * body_median_size
    ) or (line.bold_ratio is not None and line.bold_ratio >= 0.6)
    return signals >= 2 and strong_cue


def _build_lines(word_records, cfg) -> List[Line]:
    """Group word_records by page + rounded y0 + column into Line objects.

    Computes per-line: text, bbox, size_max, size_median, bold_ratio,
    caps_ratio, x0, gap_before, page.
    Also computes line_pitch = median Δy between consecutive lines.
    """
    # Group by (page, rounded y0) first, then split by x0 gaps (columns)
    page_y0_dict: Dict[Tuple[int, int], List] = {}
    for wr in word_records:
        page = getattr(wr, "page", 1)
        y0 = round(wr.bbox[1] / 10) * 10  # round to nearest 10pt line bucket
        key = (page, y0)
        page_y0_dict.setdefault(key, []).append(wr)

    # For each (page, y0) group, split into columns by x0 gaps
    line_dict: Dict[Tuple[int, int, int], List] = {}  # (page, y0, column) -> words
    for (page, y0), wrs in page_y0_dict.items():
        wrs_sorted = sorted(wrs, key=lambda w: round(w.bbox[0]))
        if not wrs_sorted:
            continue
        
        # Split into columns by large x0 gaps (> 80pt)
        columns = []
        current_col = [wrs_sorted[0]]
        for w in wrs_sorted[1:]:
            prev_x1 = current_col[-1].bbox[2]
            curr_x0 = w.bbox[0]
            if curr_x0 - prev_x1 > 80:  # significant gap = new column
                columns.append(current_col)
                current_col = [w]
            else:
                current_col.append(w)
        columns.append(current_col)
        
        for col_idx, col_wrs in enumerate(columns):
            line_dict[(page, y0, col_idx)] = col_wrs

    # Sort keys by (page, y0, column)
    sorted_keys = sorted(line_dict.keys(), key=lambda k: (k[0], k[1], k[2]))

    lines: List[Line] = []
    prev_y1: Optional[float] = None
    prev_page: Optional[int] = None
    y_positions: List[float] = []

    for key in sorted_keys:
        page, y0_bucket, col_idx = key
        wrs = sorted(line_dict[key], key=lambda w: round(w.bbox[0]))

        # Merge text left-to-right
        text_parts = [w.text for w in wrs if w.text.strip()]
        text = " ".join(text_parts)

        # Bounding box
        x0 = min(w.bbox[0] for w in wrs)
        y0 = min(w.bbox[1] for w in wrs)
        x1 = max(w.bbox[2] for w in wrs)
        y1 = max(w.bbox[3] for w in wrs)
        bbox = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]

        # Typography
        sizes = [w.size for w in wrs if w.size is not None]
        size_max = max(sizes) if sizes else None
        size_median = sorted(sizes)[len(sizes) // 2] if sizes else None

        bold_count = sum(1 for w in wrs if w.bold)
        bold_ratio = bold_count / len(wrs) if wrs else None

        # Caps ratio
        alpha_chars = [c for c in text if c.isalpha()]
        caps_ratio = sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars) if alpha_chars else None

        # Gap before (only compare with previous line on same page)
        gap_before = None
        if prev_y1 is not None and page == prev_page:
            gap_before = round(y0 - prev_y1, 1)

        line = Line(
            text=text,
            bbox=bbox,
            size_max=size_max,
            size_median=size_median,
            bold_ratio=bold_ratio,
            caps_ratio=caps_ratio,
            x0=round(x0, 1),
            gap_before=gap_before,
            page=page,
            word_ids=[w.word_id for w in wrs],
        )
        lines.append(line)
        y_positions.append(y0)
        prev_y1 = y1
        prev_page = page

    # Compute line_pitch = median Δy between consecutive lines on same page
    page_y_positions: Dict[int, List[float]] = {}
    for line in lines:
        page_y_positions.setdefault(line.page, []).append(line.bbox[1])

    line_pitches: List[float] = []
    for page, ys in page_y_positions.items():
        if len(ys) >= 2:
            ys_sorted = sorted(ys)
            deltas = [ys_sorted[i] - ys_sorted[i - 1] for i in range(1, len(ys_sorted)) if ys_sorted[i] - ys_sorted[i - 1] > 0]
            if deltas:
                line_pitches.append(sorted(deltas)[len(deltas) // 2])

    line_pitch = sorted(line_pitches)[len(line_pitches) // 2] if line_pitches else 12.0

    # Compute body_median_size from all lines
    all_sizes = [l.size_median for l in lines if l.size_median is not None]
    body_median_size = sorted(all_sizes)[len(all_sizes) // 2] if all_sizes else None

    # Assign gap_before and line_pitch to each line
    for line in lines:
        # Recompute gap_before more precisely using previous line's y1
        pass  # already computed above

    # Set body_median_size on config temporarily? No, just pass to heading detection
    return lines, body_median_size, line_pitch


def _classify_lines(lines: List[Line], body_median_size: Optional[float], cfg) -> List[Line]:
    """Classify each line as HEADING, BODY, LIST_ITEM, or PAGE_FURNITURE."""
    # First pass: detect headings
    for line in lines:
        if _is_heading_line(line, body_median_size, cfg):
            line.line_class = "HEADING"

    # Second pass: detect PAGE_FURNITURE (same text at same position on >= 2 pages)
    from collections import Counter, defaultdict
    text_pos_pages: Dict[Tuple[str, int], Set[int]] = defaultdict(set)
    for line in lines:
        key = (line.text.strip().lower(), round(line.x0 or 0))
        text_pos_pages[key].add(line.page)

    for line in lines:
        key = (line.text.strip().lower(), round(line.x0 or 0))
        if len(text_pos_pages[key]) >= 2:
            line.line_class = "PAGE_FURNITURE"

    # Third pass: detect LIST_ITEM (lines starting with bullet/number/dash)
    list_marker_re = re.compile(r"^[\d\)\.\-]\s+|^[\u2022\u2013\u2014]\s+")
    for line in lines:
        if line.line_class == "HEADING" or line.line_class == "PAGE_FURNITURE":
            continue
        if list_marker_re.match(line.text.strip()):
            line.line_class = "LIST_ITEM"

    return lines


def _canonical_for(text: str, allow_contains: bool = False) -> Optional[str]:
    """Map a heading text to its canonical section name.

    Exact alias / alias-prefix match always; with allow_contains (typography
    HEADING lines only) also a whole-word alias contained in the heading,
    e.g. "Technical Skills & Tools" -> skills.
    """
    text_l = text.strip().lower().rstrip(":").strip()
    if not text_l:
        return None
    canonical = _ALIAS_TO_CANONICAL.get(text_l)
    if canonical:
        return canonical
    for alias, canon in _ALIAS_TO_CANONICAL.items():
        if text_l.startswith(alias + " ") or text_l.startswith(alias + ":"):
            return canon
    if allow_contains and len(text_l) <= 40:
        # Longest alias first so "work experience" wins over "experience".
        for alias in sorted(_ALIAS_TO_CANONICAL, key=len, reverse=True):
            if re.search(r"\b" + re.escape(alias) + r"\b", text_l):
                return _ALIAS_TO_CANONICAL[alias]
    return None


def _has_typography_heading_signal(line: Line, body_median_size: Optional[float], cfg) -> bool:
    """A non-alias line is a section heading only with a real typography cue
    (size ratio, or bold + caps), never Title-Case alone (P0-4c)."""
    text = line.text.strip()
    if not text or len(text) > 60 or text.endswith((".", ",")):
        return False
    if sum(c.isdigit() for c in text) > 2 or "@" in text or len(text.split()) > 5:
        return False
    big = (
        line.size_max is not None and body_median_size
        and line.size_max >= cfg.heading_size_ratio * body_median_size
    )
    alpha = [c for c in text if c.isalpha()]
    caps = bool(alpha) and sum(c.isupper() for c in alpha) / len(alpha) >= 0.7
    bold = line.bold_ratio is not None and line.bold_ratio >= 0.6
    return bool(big or (bold and caps))


def _segment_sections(
    lines: List[Line],
    cfg,
    line_pitch: Optional[float] = None,
    body_median_size: Optional[float] = None,
) -> Tuple[List[SchemaSection], List[str]]:
    """Segment lines into sections (Section 8.8).

    - Lines before the first heading are kept as an implicit "contact" header
      section (name / title / contact block) instead of being dropped (P0-4a).
    - Section text keeps line breaks ("\n"-joined) (P0-4b).
    - Headings: canonical alias lines, plus typography HEADING lines once the
      first alias heading has been seen (P0-4c).
    - Gap splits use the measured line pitch, not a hard-coded 12pt (P0-4d),
      and only on HEADING-class lines so real sections are not fragmented.
    """
    sections: List[SchemaSection] = []
    rule_flags: List[str] = []
    seen_sections: Set[str] = set()
    pitch = line_pitch if line_pitch and line_pitch > 0 else 12.0

    current: Optional[SchemaSection] = None
    seen_alias_heading = False
    alias_heading_sizes: List[float] = []  # sizes of canonical section headings seen

    def _extend(sec: SchemaSection, line: Line, line_idx: int) -> None:
        sec.text = (sec.text + "\n" + line.text) if sec.text else line.text
        sec.end_line = line_idx
        if line.word_ids:
            sec.word_ids.extend(line.word_ids)
        if line.bbox and len(line.bbox) >= 4:
            if not sec.bbox:
                sec.bbox = list(line.bbox)
            else:
                sec.bbox[0] = min(sec.bbox[0], line.bbox[0])
                sec.bbox[1] = min(sec.bbox[1], line.bbox[1])
                sec.bbox[2] = max(sec.bbox[2], line.bbox[2])
                sec.bbox[3] = max(sec.bbox[3], line.bbox[3])

    for line_idx, line in enumerate(lines):
        if line.line_class == "PAGE_FURNITURE":
            continue
        canonical = _canonical_for(line.text)
        typo_heading = False
        header_open = current is not None and current.heading_line_id is None and current.line_class == "BODY"
        header_lines = len(current.text.splitlines()) if (header_open and current.text) else 0
        if canonical is None and line.line_class == "HEADING" and (seen_alias_heading or header_lines >= 2):
            same_tier = (
                not alias_heading_sizes or line.size_max is None
                or line.size_max >= min(alias_heading_sizes) - 0.5
            )
            if same_tier and _has_typography_heading_signal(line, body_median_size, cfg):
                typo_heading = True
                canonical = _canonical_for(line.text, allow_contains=True)

        gap_start = (
            current is not None
            and seen_alias_heading
            and line.line_class == "HEADING"
            and line.gap_before is not None
            and line.gap_before > cfg.gap_ratio * pitch
            and _has_typography_heading_signal(line, body_median_size, cfg)
        )

        is_section_header = canonical is not None
        start_new = is_section_header or typo_heading or gap_start

        if start_new:
            if current:
                sections.append(current)
            if is_section_header:
                seen_alias_heading = True
                if line.size_max is not None and not typo_heading:
                    alias_heading_sizes.append(line.size_max)
                if canonical in seen_sections:
                    rule_flags.append(RULE_R2)
                seen_sections.add(canonical)
                section_name = canonical
            else:
                # Heading without a known alias: keep its own text (R5 flags it)
                section_name = line.text.strip().lower().rstrip(":") or ("section_" + str(len(sections) + 1))

            current = SchemaSection(
                name=section_name,
                text=line.text,
                start_line=line_idx,
                end_line=line_idx,
                heading_line_id=line.word_ids[0] if line.word_ids else None,
                line_class="HEADING",
            )
            if line.word_ids:
                current.word_ids.extend(line.word_ids)
            if line.bbox:
                current.bbox = list(line.bbox)
        else:
            if current is None:
                # P0-4a: implicit header block before the first heading
                current = SchemaSection(
                    name="contact",
                    text="",
                    start_line=line_idx,
                    end_line=line_idx,
                    heading_line_id=None,
                    line_class="BODY",
                )
            _extend(current, line, line_idx)

    if current:
        sections.append(current)

    # R3: Empty sections (heading with no body)
    for s in sections:
        if s.line_class == "HEADING" and "\n" not in s.text.strip():
            rule_flags.append(RULE_R3)

    # Dedup rule_flags (FIX 2)
    seen_rules = set()
    deduped = []
    for r in rule_flags:
        if r not in seen_rules:
            seen_rules.add(r)
            deduped.append(r)
    rule_flags = deduped

    return sections, rule_flags


_BULLETS = ('•', '-', '*', '●', '◦', '▪', '–')
_BULLET_CHARS = '•-*●◦▪–'


def _section_body_lines(section: SchemaSection) -> List[str]:
    """Body lines of a section (heading line removed), split on newlines."""
    raw = [l.strip() for l in section.text.split("\n") if l.strip()]
    if raw and (section.line_class == "HEADING" or section.heading_line_id is not None
                or _canonical_for(raw[0]) == section.name):
        raw = raw[1:]
    return raw


# ---------------------------------------------------------------------------
# §8.9 Content Tree extraction (behind structure_content_tree_enabled)
# ---------------------------------------------------------------------------
def _build_content_tree(
    sections: List[SchemaSection],
    fields: List[SchemaField],
    date_intervals: List[DateInterval],
    lines: List[Line],
    word_records,
    track: str,
    as_of_year: Optional[int] = None,
) -> ContentTree:
    """Build structured content tree from extracted sections and fields (§8.9).

    Only runs when config.structure_content_tree_enabled=True.
    """
    import re
    from collections import defaultdict

    # Build word index for text lookups
    index = WordIndex(word_records)

    content = ContentTree()

    # ------------------------------------------------------------------
    # Personal info (from contact section + fields)
    # ------------------------------------------------------------------
    contact_section = next((s for s in sections if s.name == "contact"), None)
    if contact_section:
        body = _section_body_lines(contact_section)
        # Name: first header line that looks like a person name (2-4 alphabetic
        # words, Title Case or ALL CAPS, no digits / @ / URL).
        for idx, cand in enumerate(body[:3]):
            words = cand.replace(".", " ").split()
            if (
                2 <= len(words) <= 4
                and all(w.isalpha() and (w.istitle() or w.isupper()) for w in words)
                and _canonical_for(cand) is None
            ):
                content.personal.name = cand
                # Title: next short line without contact data
                if idx + 1 < len(body):
                    nxt = body[idx + 1]
                    if len(nxt) <= 60 and "@" not in nxt and not any(ch.isdigit() for ch in nxt) \
                            and not URL_RE.search(nxt):
                        content.personal.title = nxt
                break

    if content.personal.name is None and lines:
        first = lines[0].text.strip()
        fw = first.split()
        if 2 <= len(fw) <= 4 and all(w.isalpha() and (w.istitle() or w.isupper()) for w in fw) \
                and _canonical_for(first) is None:
            content.personal.name = first

    # Populate from fields
    for field in fields:
        if field.name == "email":
            content.personal.email = field.value
        elif field.name == "phone":
            content.personal.phone = field.value
        elif field.name in ("linkedin", "github", "url"):
            content.personal.links.append(field.value)
        elif field.name == "location":
            content.personal.location = field.value

    # ------------------------------------------------------------------
    # Skills (from skills section)
    # ------------------------------------------------------------------
    skills_section = next((s for s in sections if s.name == "skills"), None)
    if skills_section:
        current_category = "Technical Skills"

        def _add_skill(category: str, item: str) -> None:
            item = item.strip().strip("•●◦▪*-·").strip()
            if not item:
                return
            cat = next((c for c in content.skills if c.category == category), None)
            if not cat:
                cat = SkillCategory(category=category)
                content.skills.append(cat)
            if item not in cat.items:
                cat.items.append(item)

        for sline in _section_body_lines(skills_section):
            sline = sline.lstrip("•●◦▪*-· ").strip()
            if not sline:
                continue
            m_cat = re.match(r"^([A-Za-z][A-Za-z /&+.-]{0,30}):\s*(.*)$", sline)
            if m_cat:
                current_category = m_cat.group(1).strip()
                rest = m_cat.group(2)
                for item in re.split(r"[,;|•◦▪]+", rest):
                    _add_skill(current_category, item)
            else:
                for item in re.split(r"\s*[,;|•◦▪]+\s*", sline):
                    _add_skill(current_category, item)

    # ------------------------------------------------------------------
    # Experience (from experience section)
    # ------------------------------------------------------------------
    exp_section = next((s for s in sections if s.name == "experience"), None)
    if exp_section:
        lines_exp = _section_body_lines(exp_section)
        current_entry = None
        pending_header: Optional[str] = None
        for line in lines_exp:
            # Check if line has a date range (start - end)
            date_match = _first_range(line, as_of_year)
            if date_match:
                if current_entry:
                    content.experience.append(current_entry)
                start_raw = date_match.group(1)
                end_raw = date_match.group(2)
                start_dt = _parse_date_cached(start_raw)
                end_dt = _parse_date_cached(end_raw) if not _is_present(end_raw) else None
                is_present = _is_present(end_raw)
                
                # Extract org/role from text before the date (or the preceding
                # header line when the date sits on its own line)
                before_date = line[:date_match.start()].strip().rstrip('|,–—-').strip()
                if not before_date and pending_header:
                    before_date = pending_header
                pending_header = None
                parts = [p.strip() for p in re.split(r'\s*[|,–—]\s+|\s+at\s+', before_date) if p.strip()]
                org = parts[0] if parts else None
                role = parts[1] if len(parts) > 1 else None
                
                current_entry = ExperienceEntry(
                    org=org,
                    role=role,
                    start=start_dt.isoformat() if start_dt else None,
                    end=end_dt.isoformat() if end_dt else None,
                    is_present=is_present,
                )
            elif current_entry is None:
                pending_header = line
            elif current_entry:
                # Append to current entry - check if it's tech, work, or achievement
                if re.search(r'\b(tech|stack|language|framework|tool)\b', line, re.IGNORECASE):
                    techs = re.split(r'[,;•]+', line)
                    current_entry.technologies.extend([t.strip() for t in techs if t.strip()])
                elif line.startswith(_BULLETS):
                    current_entry.work.append(line.lstrip(_BULLET_CHARS + ' ').strip())
                elif any(kw in line.lower() for kw in ['achiev', 'improv', 'increas', 'reduc', 'deliver', 'led', 'built']):
                    current_entry.achievements.append(line.strip())
                else:
                    current_entry.work.append(line.strip())
        
        if current_entry:
            content.experience.append(current_entry)

    # ------------------------------------------------------------------
    # Projects (from projects section)
    # ------------------------------------------------------------------
    proj_section = next((s for s in sections if s.name == "projects"), None)
    if proj_section:
        lines_proj = _section_body_lines(proj_section)
        current_proj = None
        for line in lines_proj:
            date_match = _first_range(line, as_of_year)
            is_bullet = line.startswith(_BULLETS)
            is_tech = bool(re.search(r'\b(tech|stack|language|framework|tool)s?\b', line, re.IGNORECASE))
            if date_match:
                if current_proj:
                    content.projects.append(current_proj)
                start_raw = date_match.group(1)
                end_raw = date_match.group(2)
                start_dt = _parse_date_cached(start_raw)
                end_dt = _parse_date_cached(end_raw) if not _is_present(end_raw) else None
                is_present = _is_present(end_raw)
                
                # Project name from line before date
                name_part = line[:date_match.start()].strip().rstrip('|•-')
                current_proj = ProjectEntry(
                    name=name_part or None,
                    start=start_dt.isoformat() if start_dt else None,
                    end=end_dt.isoformat() if end_dt else None,
                    is_present=is_present,
                )
            elif not is_bullet and not is_tech and len(line) < 80 and (
                current_proj is None or current_proj.work or current_proj.achievements
            ):
                # New undated project title line
                if current_proj:
                    content.projects.append(current_proj)
                current_proj = ProjectEntry(name=line.rstrip('|•-').strip())
            elif current_proj:
                if is_tech:
                    techs = re.split(r'[,;•]+', line.split(':', 1)[-1])
                    current_proj.technologies.extend([t.strip() for t in techs if t.strip()])
                elif line.startswith(_BULLETS):
                    current_proj.work.append(line.lstrip(_BULLET_CHARS + ' ').strip())
                elif any(kw in line.lower() for kw in ['achiev', 'improv', 'increas', 'reduc', 'deliver', 'led', 'built']):
                    current_proj.achievements.append(line.strip())
                elif not current_proj.role and len(line) < 80:
                    # Might be role
                    current_proj.role = line
        
        if current_proj:
            content.projects.append(current_proj)

    # ------------------------------------------------------------------
    # Education (from education section)
    # ------------------------------------------------------------------
    edu_section = next((s for s in sections if s.name == "education"), None)
    if edu_section:
        lines_edu = _section_body_lines(edu_section)
        for line in lines_edu:
            # Look for degree, institution, date
            degree = None
            institution = None
            field = None
            start = None
            end = None
            score = None
            
            # Extract date range
            date_match = _first_range(line, as_of_year)
            if date_match:
                start_dt = _parse_date_cached(date_match.group(1))
                end_dt = _parse_date_cached(date_match.group(2)) if not _is_present(date_match.group(2)) else None
            else:
                start_dt = None
                end_dt = None
            
            # Heuristics for degree/institution
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 2:
                institution = parts[0]
                degree = parts[1]
            elif len(parts) == 1:
                # Try to split by comma
                comma_parts = [p.strip() for p in parts[0].split(',')]
                if len(comma_parts) >= 2:
                    institution = comma_parts[0]
                    degree = comma_parts[1]
                else:
                    institution = parts[0]
            
            # Look for CGPA/GPA/score
            score_match = re.search(r'(CGPA|GPA|score)[: ]*([\d.]+)', line, re.IGNORECASE)
            if score_match:
                score = score_match.group(2)
            
            content.education.append(EducationEntry(
                institution=institution,
                degree=degree,
                field=field,
                start=start_dt.isoformat() if start_dt else None,
                end=end_dt.isoformat() if end_dt else None,
                score=score,
            ))

    # ------------------------------------------------------------------
    # Certifications (from certifications section)
    # ------------------------------------------------------------------
    cert_section = next((s for s in sections if s.name == "certifications"), None)
    if cert_section:
        lines_cert = _section_body_lines(cert_section)
        for line in lines_cert:
            # Look for name, issuer, date
            name = None
            issuer = None
            cert_date = None
            
            date_match = re.search(r'\b([A-Za-z]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})\b', line)
            if date_match:
                cert_dt = _parse_date_cached(date_match.group(1))
            else:
                cert_dt = None
            
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 2:
                name = parts[0]
                issuer = parts[1]
            elif len(parts) == 1:
                comma_parts = [p.strip() for p in parts[0].split(',')]
                if len(comma_parts) >= 2:
                    name = comma_parts[0]
                    issuer = comma_parts[1]
                else:
                    name = parts[0]
            
            content.certifications.append(CertificationEntry(
                name=name,
                issuer=issuer,
                date=cert_dt.isoformat() if cert_dt else None,
            ))

    return content
# ---------------------------------------------------------------------------
# Manipulation flag mapping (Section 8.5) - P2: one flag per family per word
# ---------------------------------------------------------------------------
# Stage 2 word flags are rule ids (INVISIBLE_OPACITY, COVERED_BY_SHAPE, ...);
# legacy lower-case free-text flags ("invisible", "hidden", ...) still map.
_M_FAMILIES = [
    # (flag id, severity, evidence verb, exact Stage 2 rule ids, legacy substrings)
    (FLAG_M1, "High", "hidden by styling",
     {"INVISIBLE_OPACITY", "INVISIBLE_RENDER_MODE", "HIDDEN_TEXT", "TINY_FONT"}, ("invisible", "hidden")),
    (FLAG_M2, "High", "has a remapped / anomalous glyph",
     {"FONT_ANOMALY", "PRIVATE_USE", "GARBLED"}, ("remap", "glyph")),
    (FLAG_M3, "High", "is overlapped / covered",
     {"COVERED_BY_SHAPE"}, ("overlap", "covered")),
    (FLAG_M4, "Medium", "is extracted but not visible",
     {"NOT_VISIBLE", "OFF_PAGE", "UNCORROBORATED_NOT_VISIBLE"}, ("not_visible", "off_page")),
    (FLAG_M5, "High", "has an anomalous font map",
     {"ANOMALOUS_FONT_MAP"}, ("anomalous_font", "font_anomaly")),
]
_M_RULE_IDS: Set[str] = set().union(*(fam[3] for fam in _M_FAMILIES))


def _manipulation_flags_for_word(wr) -> List[ManipulationFlag]:
    """Map a word's Stage 2 flags to M1-M5 with no double counting: each family
    fires at most once per word, and M4 (not visible) is not added when the
    same word is already M1 (hidden by styling)."""
    raw = [str(f) for f in (getattr(wr, "flags", None) or [])]
    out: List[ManipulationFlag] = []
    fired: Set[str] = set()
    for flag_id, severity, verb, rule_ids, legacy in _M_FAMILIES:
        hit = next(
            (f for f in raw if f in rule_ids or (
                f not in _M_RULE_IDS  # legacy free-text flags only
                and any(sub in f.lower() for sub in legacy)
                and not (flag_id == FLAG_M1 and "not_visible" in f.lower())
            )),
            None,
        )
        if hit is None:
            continue
        if flag_id == FLAG_M4 and FLAG_M1 in fired:
            continue  # same hidden word: count once (M1)
        if flag_id == FLAG_M2 and FLAG_M5 in fired:
            continue
        fired.add(flag_id)
        out.append(ManipulationFlag(
            flag_id=flag_id,
            rule_id=flag_id,
            evidence=f"Word '{wr.text}' {verb} ({hit})",
            severity=severity,
            bbox=list(wr.bbox),
            word_ids=[wr.word_id],
        ))
    return out


def extract_structure(clean_text: str, word_records, track: str = "resume", uploaded_at: Optional[float] = None, flag_records=None) -> StructureResult:
    """Extract structured data from clean text + word records.

    Optimizations over previous implementation:
    - WordIndex: O(1) text→word_id lookup (was O(n*m) linear scan)
    - Position-aware section detection using bbox y-coordinates
    - Memoized date parsing
    - Conservation ledger for audit trail
    - Date intervals with 'Present' → as_of handling
    - Rule families R1-R11, F1-F6, J1-J3
    - Manipulation flags M1-M5
    - Labels: CONTRADICTION/CONFLICT/FACT/NOT_EVALUATED
    - Line-level structure with typography + gap cues (Section 8.8), gated behind
      config.structure_layout_enabled
    """
    ledger: List[Dict] = []
    rule_flags: List[str] = []
    manipulation_flags: List[ManipulationFlag] = []
    labels: List[Dict[str, str]] = []
    proposer: Optional[Dict] = None

    # Defensive: raw OcrBox objects (no word_id / flags / size) -> word records
    word_records = _as_word_records(word_records)
    if flag_records is not None:
        flag_records = _as_word_records(flag_records)

    def ledger_entry(event: str, payload: dict) -> None:
        entry = {"event": event, "payload": payload}
        ledger.append(entry)

    # Build O(1) word index
    index = WordIndex(word_records)

    # Determine as_of date for "Present" handling
    as_of_date: Optional[date] = None
    if uploaded_at:
        try:
            as_of_date = datetime.fromtimestamp(uploaded_at).date()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Line building + section detection
    # ------------------------------------------------------------------
    lines: List[Line] = []
    body_median_size: Optional[float] = None
    line_pitch: float = 12.0

    if config.structure_layout_enabled and word_records:
        lines, body_median_size, line_pitch = _build_lines(word_records, config)
        lines = _classify_lines(lines, body_median_size, config)
        sections, seg_rule_flags = _segment_sections(
            lines, cfg=config, line_pitch=line_pitch, body_median_size=body_median_size,
        )
        rule_flags.extend(seg_rule_flags)
    else:
        # Fallback: original line-based detection from clean_text
        # Build Line objects for conservation ledger
        lines_text = [ln.strip() for ln in clean_text.splitlines() if ln.strip()]
        y = 0.0
        for idx, line_text in enumerate(lines_text):
            line = Line(
                text=line_text,
                bbox=[0.0, round(y, 1), 612.0, round(y + 12.0, 1)],
                size_max=None,
                size_median=None,
                bold_ratio=None,
                caps_ratio=None,
                x0=0.0,
                gap_before=None if idx == 0 else 12.0,
                page=1,
                line_class="BODY",
                word_ids=[],
            )
            lines.append(line)
            y += 12.0
        
        sections: List[SchemaSection] = []
        current: Optional[SchemaSection] = None
        seen_sections: Set[str] = set()

        for idx, line_text in enumerate(lines_text):
            is_header, canonical = _is_section_header_legacy(line_text)

            if is_header:
                if canonical in seen_sections:
                    rule_flags.append(RULE_R2)
                seen_sections.add(canonical)

                if current:
                    sections.append(current)
                current = SchemaSection(
                    name=canonical,
                    text=line_text,
                    start_line=idx,
                    end_line=idx,
                )
            else:
                if current is None:
                    # P0-4a: implicit header block before the first heading
                    current = SchemaSection(
                        name="contact", text=line_text, start_line=idx, end_line=idx,
                    )
                else:
                    current.text += "\n" + line_text
                    current.end_line = idx

        if current:
            sections.append(current)

        ledger_entry("sections_extracted", {"count": len(sections), "names": [s.name for s in sections]})

    # ------------------------------------------------------------------
    # Field extraction with WordIndex (O(1) lookups)
    # ------------------------------------------------------------------
    fields: List[SchemaField] = []

    def add_field(name: str, value: str, needle: str) -> None:
        wids, bbox = index.find_all(needle)
        fields.append(SchemaField(
            name=name,
            value=value,
            word_ids=wids,
            bbox=bbox,
        ))
        ledger_entry("field_extracted", {"name": name, "value": value, "word_id": wids[0] if wids else None})

    for m in EMAIL_RE.finditer(clean_text):
        add_field("email", m.group(0), m.group(0))

    for a, b in phone_spans(clean_text):
        add_field("phone", clean_text[a:b], clean_text[a:b])

    for m in URL_RE.finditer(clean_text):
        add_field("url", m.group(0), m.group(0))

    for m in LINKEDIN_RE.finditer(clean_text):
        add_field("linkedin", m.group(0), m.group(0))

    for m in GITHUB_RE.finditer(clean_text):
        add_field("github", m.group(0), m.group(0))

    # ------------------------------------------------------------------
    # Date interval extraction with start/end pairing
    # ------------------------------------------------------------------
    date_intervals: List[DateInterval] = []
    date_fields: List[Tuple[SchemaField, Optional[date]]] = []

    # First pass: find all date tokens with their positions (never inside a
    # phone / email / URL span)
    _nd_spans = non_date_spans(clean_text)
    _as_of_year = as_of_date.year if as_of_date else None
    date_matches = [m for m in DATE_RE.finditer(clean_text) if not _overlaps(m.start(), m.end(), _nd_spans)]
    date_tokens = []
    for m in date_matches:
        raw = m.group(0)
        parsed = _parse_date_cached(raw)
        # look up without consuming: the range pass links the same words
        wids, bbox = index.lookup_all(raw)
        date_tokens.append({
            "raw": raw,
            "parsed": parsed,
            "start": m.start(),
            "end": m.end(),
            "word_id": wids[0] if wids else None,
            "word_ids": wids,
            "bbox": bbox,
        })

    # Second pass: detect date ranges (start - end patterns)
    # Look for patterns like "Jan 2020 - Jun 2020" or "Jan 2020 to Jun 2020"
    range_pattern = RANGE_RE

    used_tokens = set()
    for m in range_matches(clean_text, _as_of_year, _nd_spans):
        start_raw = m.group("start")
        end_raw = m.group("end")
        start_parsed = _parse_date_cached(start_raw)
        end_parsed = _parse_date_cached(end_raw) if not _is_present(end_raw) else None
        
        # Find matching tokens (all words of both ends)
        start_wids, start_bbox = index.find_all(start_raw)
        end_wids, end_bbox = index.find_all(end_raw)
        
        is_present = _is_present(end_raw)
        end_date = as_of_date if is_present else end_parsed
        
        date_intervals.append(DateInterval(
            start=start_parsed.isoformat() if start_parsed else None,
            end=end_date.isoformat() if end_date else None,
            is_present=is_present,
            raw_text=f"{start_raw} - {end_raw}",
            word_ids=start_wids + [w for w in end_wids if w not in start_wids],
            bbox=_union_bbox(start_bbox, end_bbox),
        ))
        
        # Mark tokens as used (by raw text)
        used_tokens.add(start_raw)
        used_tokens.add(end_raw)

    # Third pass: create intervals for remaining unpaired dates
    # Each unpaired date becomes a start date (no end)
    for dt in date_tokens:
        if dt["raw"] in used_tokens:
            continue
        parsed = dt["parsed"]
        wid = dt["word_id"]
        bbox = dt["bbox"]
        raw = dt["raw"]
        
        field = SchemaField(
            name="date",
            value=raw,
            word_ids=list(dt["word_ids"]),
            bbox=bbox,
        )
        fields.append(field)
        date_fields.append((field, parsed))
        
        date_intervals.append(DateInterval(
            start=parsed.isoformat() if parsed else None,
            end=None,
            is_present=False,
            raw_text=raw,
            word_ids=list(dt["word_ids"]),
            bbox=bbox,
        ))

    # Handle standalone "Present" as end date for most recent interval
    present_pattern = re.compile(r"\bpresent\b", re.IGNORECASE)
    for m in present_pattern.finditer(clean_text):
        m_start = m.start()
        # Find the most recent date interval before this "Present"
        preceding_intervals = [
            (di, idx) for idx, di in enumerate(date_intervals)
            if clean_text.find(di.raw_text, 0, m_start) != -1
        ]
        if preceding_intervals and as_of_date:
            preceding_intervals.sort(key=lambda x: clean_text.find(x[0].raw_text, 0, m_start))
            di, _ = preceding_intervals[-1]
            if di.end is None:  # Only set if not already set by range
                di.end = as_of_date
                di.is_present = True

    # R8: Future dates, relative to the upload's as_of date (deterministic;
    # never date.today()). Without an as_of date R8 is not evaluated.
    if as_of_date is not None:
        for field, parsed in date_fields:
            if parsed and parsed > as_of_date:
                rule_flags.append(RULE_R8)
                field.name = "date:future"
        for di in date_intervals:
            for iso in (di.start, None if di.is_present else di.end):
                d = _parse_iso(iso)
                if d and d > as_of_date and RULE_R8 not in rule_flags:
                    rule_flags.append(RULE_R8)

    # R9: End before start - validated per interval (end >= start), not by
    # comparing a sorted list (which can never decrease).
    for di in date_intervals:
        d_start, d_end = _parse_iso(di.start), _parse_iso(di.end)
        if d_start and d_end and not di.is_present and d_end < d_start:
            if RULE_R9 not in rule_flags:
                rule_flags.append(RULE_R9)
            fields.append(SchemaField(
                name="date:end_before_start", value=di.raw_text,
                word_ids=list(di.word_ids), bbox=list(di.bbox),
            ))

    # R11: Inconsistent date formats (format set computed once; F1 reuses it)
    formats_seen = _date_formats(clean_text, _nd_spans)
    if len(formats_seen) > 1:
        rule_flags.append(RULE_R11)

    ledger_entry("fields_extracted", {"count": len(fields), "date_intervals": len(date_intervals)})

    # ------------------------------------------------------------------
    # Labels (Section 8.4)
    # ------------------------------------------------------------------
    label_map: Dict[str, str] = {}
    for field in fields:
        if field.name.startswith("date:"):
            label_map[field.value] = LABEL_CONFLICT
        elif field.name in ("email", "phone", "linkedin", "github", "url"):
            label_map[field.value] = LABEL_FACT
        else:
            label_map[field.value] = LABEL_NOT_EVALUATED

    labels = [{"field": k, "label": v} for k, v in label_map.items()]

    # ------------------------------------------------------------------
    # Manipulation flags M1-M5 (from Stage 2 findings passed via word_records.flags)
    # ------------------------------------------------------------------
    # flag_records: optional superset (incl. words excluded from clean_text)
    # used only for manipulation evidence; structure uses word_records only.
    _mf_records = flag_records if flag_records is not None else word_records
    for wr in _mf_records:
        for mf in _manipulation_flags_for_word(wr):
            manipulation_flags.append(mf)

    ledger_entry("manipulation_flags", {"count": len(manipulation_flags)})

    # ------------------------------------------------------------------
    # Track-specific rules
    # ------------------------------------------------------------------
    if track == "job_description":
        # J1: Missing requirements section
        if not any(s.name == "skills" for s in sections):
            rule_flags.append(RULE_J1)
        # J2: Missing responsibilities
        if not any(s.name in ("experience",) for s in sections):
            rule_flags.append(RULE_J2)
        # J3: Vague qualifications (heuristic: skills section very short)
        skills_sec = next((s for s in sections if s.name == "skills"), None)
        if skills_sec and len(skills_sec.text.split()) < 10:
            rule_flags.append(RULE_J3)

    # R1: Missing required sections (resume track)
    if track == "resume":
        has_contact = any(s.name == "contact" for s in sections)
        has_experience = any(s.name == "experience" for s in sections)
        if not has_contact:
            rule_flags.append(RULE_R1)
        if not has_experience:
            rule_flags.append(RULE_R1)

    # R4: Out-of-order sections (Section 8.4)
    section_order_indices = []
    for s in sections:
        if s.name in SECTION_ORDER_INDEX:
            section_order_indices.append(SECTION_ORDER_INDEX[s.name])
        else:
            section_order_indices.append(len(SECTION_ORDER))  # unknown sections sort last
    for i in range(1, len(section_order_indices)):
        if section_order_indices[i] < section_order_indices[i - 1]:
            rule_flags.append(RULE_R4)
            break

    # R5: Unknown section (not in canonical alias list)
    for s in sections:
        if s.name not in SECTION_ALIASES:
            rule_flags.append(RULE_R5)
            break

    # R6: Invalid email format - scan for @ patterns not matching EMAIL_RE
    for m in LOOSE_EMAIL_RE.finditer(clean_text):
        candidate = m.group(0)
        if not EMAIL_RE.fullmatch(candidate):
            rule_flags.append(RULE_R6)
            break

# R7: Invalid phone format - scan for phone-like patterns not matching PHONE_RE
    # Ignore digit runs that are part of email addresses (preceded by @ or in email context)
    email_spans = [(m.start(), m.end()) for m in EMAIL_RE.finditer(clean_text)]
    
    def _in_email(span_start: int, span_end: int) -> bool:
        for e_start, e_end in email_spans:
            if span_start >= e_start and span_end <= e_end:
                return True
        return False
    
    for m in LOOSE_PHONE_RE.finditer(clean_text):
        candidate = m.group(0)
        # Skip if this match is inside an email address
        if _in_email(m.start(), m.end()):
            continue
        if not PHONE_RE.fullmatch(candidate):
            # Additional check: only flag if it looks like a phone number (7+ digits)
            # This avoids flagging short digit runs like "123456" which are likely not phones
            digits_only = re.sub(r"\D", "", candidate)
            if len(digits_only) >= 7:
                rule_flags.append(RULE_R7)
                break

    # R10: Employment gap > 6 months between the END of one range and the
    # START of the next (ranges ordered by start; overlaps are not gaps).
    ranges = []
    for di in date_intervals:
        d_start = _parse_iso(di.start)
        d_end = as_of_date if di.is_present else _parse_iso(di.end)
        if d_start and d_end and d_end >= d_start:
            ranges.append((d_start, d_end))
    ranges.sort()
    covered_until = None
    for d_start, d_end in ranges:
        if covered_until is not None and (d_start - covered_until).days > 180:  # ~6 months
            rule_flags.append(RULE_R10)
            break
        covered_until = d_end if covered_until is None else max(covered_until, d_end)

    # F1: Mixed date formats (same format set as R11)
    if len(formats_seen) > 1:
        rule_flags.append(RULE_F1)

    # F2: Inconsistent header font sizes (when layout enabled)
    if config.structure_layout_enabled:
        heading_sizes = []
        for line in lines:
            if line.line_class == "HEADING" and line.size_max is not None:
                heading_sizes.append(round(line.size_max, 1))
        if len(heading_sizes) >= 2 and len(set(heading_sizes)) > 1:
            rule_flags.append(RULE_F2)

        # F3: Overlapping text blocks - only words on the SAME page and line,
        # overlapping by at least F3_MIN_OVERLAP of the smaller box (kerning /
        # touching boxes are not overlaps)
        if _has_f3_overlap(word_records):
            rule_flags.append(RULE_F3)

        # F4: Text outside margins (page width 612pt, margins ~40pt)
        for line in lines:
            if line.bbox and len(line.bbox) >= 4:
                if line.bbox[0] < 40 or line.bbox[2] > 572:
                    rule_flags.append(RULE_F4)
                    break

        # F5: Unusual character spacing (bbox width vs text length)
        for line in lines:
            if line.bbox and len(line.bbox) >= 4 and line.text.strip():
                width = line.bbox[2] - line.bbox[0]
                char_count = len(line.text.strip())
                if char_count > 0 and width / char_count > 15:  # >15pt per char is unusual
                    rule_flags.append(RULE_F5)
                    break

        # F6: Watermark/background (PAGE_FURNITURE lines)
        if any(l.line_class == "PAGE_FURNITURE" for l in lines):
            rule_flags.append(RULE_F6)

    ledger_entry("rule_flags", {"count": len(rule_flags), "flags": rule_flags})

    # Add sections_extracted ledger entry
    ledger_entry("sections_extracted", {"count": len(sections), "names": [s.name for s in sections]})

    # ------------------------------------------------------------------
    # §8.7 Optional proposer with agreement gate (behind structure_proposer_enabled)
    # ------------------------------------------------------------------
    proposer = None
    if config.structure_proposer_enabled:
        # P2: an independent proposer (alias-only segmentation over clean_text)
        # is compared with the primary segmentation; agreement is computed,
        # never hard-coded.
        proposed = set()
        for ln in clean_text.splitlines():
            is_h, canon = _is_section_header_legacy(ln)
            if is_h and canon in SECTION_ALIASES:
                proposed.add(canon)
        primary = {s.name for s in sections if s.name in SECTION_ALIASES and s.heading_line_id is not None}
        if not primary:
            primary = {s.name for s in sections if s.name in SECTION_ALIASES and s.line_class == "HEADING"}
        union = proposed | primary
        agreement = round(len(proposed & primary) / len(union), 3) if union else 1.0
        threshold = float(getattr(config, "proposer_agreement_threshold", 0.8))
        agreed = agreement >= threshold
        proposer = {
            "proposer_id": f"proposer_{track}_{hashlib.sha256(clean_text.encode()).hexdigest()[:8]}",
            "agreed": agreed,
            "agreement": agreement,
            "threshold": round(threshold, 3),
            "agreement_gate": "passed" if agreed else "failed",
            "sections_reviewed": [s.name for s in sections],
            "proposer_sections": sorted(proposed),
            "only_in_primary": sorted(primary - proposed),
            "only_in_proposer": sorted(proposed - primary),
        }
        ledger_entry("proposer_agreement", {
            "proposer_id": proposer["proposer_id"],
            "agreed": proposer["agreed"],
            "agreement": agreement,
            "sections_count": len(sections),
        })

    # ------------------------------------------------------------------
    # Upgrade conservation ledger to line/char-level (placed vs unplaced)
    # ------------------------------------------------------------------
    # P1-11: total = every extracted line; placed = lines that actually landed
    # in a section; anything dropped (page furniture, lines outside any
    # section) shows up as unplaced.
    section_word_ids: Set[str] = set()
    section_line_ranges: List[Tuple[int, int]] = []
    for sec in sections:
        section_word_ids.update(sec.word_ids)
        section_line_ranges.append((sec.start_line, sec.end_line))
    placed_idx: List[int] = []
    unplaced_idx: List[int] = []
    for i, l in enumerate(lines):
        if l.line_class == "PAGE_FURNITURE":
            placed = False
        elif l.word_ids:
            placed = all(w in section_word_ids for w in l.word_ids)
        else:
            placed = any(a <= i <= b for a, b in section_line_ranges)
        (placed_idx if placed else unplaced_idx).append(i)
    total_chars = sum(len(l.text) for l in lines)
    placed_chars = sum(len(lines[i].text) for i in placed_idx)
    unplaced_chars = total_chars - placed_chars
    ledger_entry("conservation_line_char_level", {
        "total_chars": total_chars,
        "placed_chars": placed_chars,
        "unplaced_chars": unplaced_chars,
        "line_count": len(lines),
        "placed_lines": len(placed_idx),
        "unplaced_line_indices": unplaced_idx,
    })

    # ------------------------------------------------------------------
    # §8.9 Content tree (when structure_content_tree_enabled)
    # ------------------------------------------------------------------
    content_tree = None
    if config.structure_content_tree_enabled:
        content_tree = _build_content_tree(
            sections=sections,
            fields=fields,
            date_intervals=date_intervals,
            lines=lines,
            word_records=word_records,
            track=track,
            as_of_year=as_of_date.year if as_of_date else None,
        )

    # ------------------------------------------------------------------
    # Seal: record_root + pii_ref
    # ------------------------------------------------------------------
    record_payload = {
        "sections": [s.model_dump() for s in sections],
        "fields": [f.model_dump() for f in fields],
"date_intervals": [
                {
                    "start": di.start,
                    "end": di.end,
                    "is_present": di.is_present,
                    "raw_text": di.raw_text,
                }
                for di in date_intervals
            ],
        "rule_flags": rule_flags,
        "manipulation_flags": [
            {"flag_id": mf.flag_id, "rule_id": mf.rule_id, "evidence": mf.evidence, "severity": mf.severity}
            for mf in manipulation_flags
        ],
        "labels": labels,
        "track": track,
        "proposer": proposer,
        "lines": [
            {
                "text": l.text,
                "bbox": l.bbox,
                "size_max": round(l.size_max, 1) if l.size_max is not None else None,
                "size_median": round(l.size_median, 1) if l.size_median is not None else None,
                "bold_ratio": round(l.bold_ratio, 2) if l.bold_ratio is not None else None,
                "caps_ratio": round(l.caps_ratio, 2) if l.caps_ratio is not None else None,
                "x0": round(l.x0, 1) if l.x0 is not None else None,
                "gap_before": round(l.gap_before, 1) if l.gap_before is not None else None,
                "page": l.page,
                "line_class": l.line_class,
                "word_ids": l.word_ids,
            }
            for l in lines
        ],
        "content_tree": dataclasses.asdict(content_tree) if content_tree else None,
    }
    record_root = record_hash(record_payload)

    # PII ref: hash of PII fields only (pointer to encrypted PII store, not the PII itself)
    pii_fields = [f for f in fields if f.name in ("email", "phone", "linkedin", "github")]
    pii_payload = {
        f.name: f.value for f in pii_fields
    }
    pii_ref = hashlib.sha256(
        (track + "|" + hashlib.sha256(
            __import__("json").dumps(pii_payload, sort_keys=True).encode()
        ).hexdigest()).encode()
    ).hexdigest()[:32]

    return StructureResult(
        sections=sections,
        fields=fields,
        date_intervals=date_intervals,
        labels=labels,
        rule_flags=rule_flags,
        manipulation_flags=manipulation_flags,
        conservation_ledger=ledger,
        record_root=record_root,
        pii_ref=pii_ref,
        track=track,
        lines=lines,
        proposer=proposer,
        content_tree=dataclasses.asdict(content_tree) if content_tree else None,
    )


# ---------------------------------------------------------------------------
# Legacy section header detection (fallback when structure_layout disabled)
# ---------------------------------------------------------------------------
def _is_section_header_legacy(line_text: str) -> Tuple[bool, str]:
    """Detect if a line is a section header using alias matching.

    Returns (True, canonical_name) for known aliases.
    Returns (True, raw_text) for unknown heading-like lines (so R5 can flag them).
    Returns (False, "") for non-heading lines.
    """
    line_l = line_text.strip().lower()
    if not line_l:
        return False, ""

    canonical = _ALIAS_TO_CANONICAL.get(line_l)
    if not canonical:
        for alias, canon in _ALIAS_TO_CANONICAL.items():
            if line_l == alias or line_l.startswith(alias + " ") or line_l.startswith(alias + ":"):
                canonical = canon
                break

    if not canonical:
        # Unknown heading-like line: ALL CAPS or single title-case word, short,
        # no digits, no period. (Avoid matching person names like "Jane Doe".)
        stripped = line_text.strip()
        words = stripped.split()
        is_all_caps = stripped.isupper() and len(stripped) > 1
        is_single_title_word = (
            len(words) == 1
            and words[0] == words[0].title()
            and words[0][0].isupper()
        )
        if (is_all_caps or is_single_title_word) and len(stripped) <= 60:
            if not any(c.isdigit() for c in stripped) and '.' not in stripped:
                return True, stripped  # raw name, will trigger R5
        return False, ""

    is_short = len(line_text.strip()) <= 60
    if is_short:
        return True, canonical
    return False, ""
