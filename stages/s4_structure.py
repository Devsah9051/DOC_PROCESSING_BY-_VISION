from __future__ import annotations

import bisect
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
    "summary": ["summary", "professional summary", "profile", "objective", "career objective",
                "career overview", "executive summary", "summary of qualifications", "professional profile",
                "about me", "highlights", "career summary", "personal statement", "executive profile",
                "qualifications profile", "profile summary", "career profile"],
    "experience": ["experience", "work experience", "employment", "professional experience", "work history",
                   "responsibilities", "missions", "career history", "employment history",
                   "professional background", "relevant experience", "internships", "internship"],
    # ADR-046: "qualifications" is the US skills-summary heading ("Summary of
    # Qualifications", "Core Qualifications"), not education
    "education": ["education", "academic background", "education and training", "academic qualifications",
                  "educational background", "academic history", "educational qualifications"],
    "skills": ["skills", "technical skills", "core competencies", "expertise",
               "requirements", "qualifications required", "qualifications", "core qualifications",
               "skill highlights", "technical proficiencies", "areas of expertise", "key skills", "competencies",
               "it skills", "computer skills", "soft skills", "skills and abilities", "technical expertise",
               "strengths", "key strengths", "core strengths", "capabilities", "additional capabilities",
               "key skills and competencies", "technical skills and tools"],
    "certifications": ["certifications", "certificates", "licenses", "training", "courses",
                       "licenses and certifications", "certifications and licenses", "professional development"],
    "projects": ["projects", "key projects", "selected projects", "portfolio", "academic projects",
                 "personal projects"],
    "publications": ["publications", "research publications", "papers", "presentations"],
    "awards": ["awards", "honors", "achievements", "accomplishments", "honors and awards", "awards and honors",
               "recognition", "honor societies", "honours", "honors and activities"],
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
# ADR-043: common CV sections that were counted as spurious (EN + FR)
SECTION_ALIASES.setdefault("languages", ["languages", "language skills", "langues",
                                         "competences linguistiques", "compétences linguistiques"])
SECTION_ALIASES.setdefault("interests", ["interests", "centres d'interet", "centres d'intérêt",
                                         "centres d’intérêt", "centres d’interet", "loisirs", "activities",
                                         "extracurricular activities", "activités", "activites"])
SECTION_ALIASES.setdefault("volunteering", ["volunteering", "volunteer experience", "benevolat",
                                            "bénévolat", "engagement associatif", "associations",
                                            "volunteer work", "community service", "affiliations",
                                            "professional affiliations", "memberships"])
SECTION_ALIASES["interests"].append("hobbies")
SECTION_ALIASES.setdefault("additional", ["additional information", "other information", "miscellaneous"])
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
# ADR-046: bounded and anchored at the start of a token (the lookbehind), so a
# long run of address characters without "@" is not retried from every offset
# (was quadratic: 20 k chars took 2.1 s)
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}")
# ADR-047: a number never runs across a line break (a ZIP code on the address
# line was glued to the phone below it) and may open with "(" ("(555) 123-4567"
# was read as "555) 123-4567")
PHONE_RE = re.compile(r"\+?\(?\d[\d \t().\-\u2013]{6,}\d")
_PHONE_PREFIX_RE = re.compile(r"^[\d()+\s.\-]{7,}?[\-\u2013\u2014|:]+(?=[A-Za-z])")


OCR_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@@?[A-Za-z0-9-]{1,63}(?:[.,][A-Za-z0-9-]{1,63})*[.,][A-Za-z]{2,6}\b")


def clean_email(raw: str) -> str:
    """OCR / layout glue in front of an address: "(555)123-4567-jane@x.com" ->
    "jane@x.com"; a trailing full stop is dropped."""
    local, _, domain = raw.partition("@")
    local = _PHONE_PREFIX_RE.sub("", local)
    return f"{local}@{domain.rstrip('.')}" if local and domain else raw
MONTH_YEAR_RE = re.compile(r"\b([A-Za-z]+)\s+(\d{4})\b")
URL_RE = re.compile(r"https?://[^\s<>\"]+|www\.[^\s<>\"]+")
LINKEDIN_RE = re.compile(r"linkedin\.com/in/[^\s<>\"]+", re.IGNORECASE)
GITHUB_RE = re.compile(r"github\.com/[^\s<>\"]+", re.IGNORECASE)

# Date range: "Jan 2020 - Jun 2021", "01/2020 to 03/2021", "2021 – 2024", "2019 - Present"
# ADR-046: an explicit month list (the old "mar[a-z]*" / "jun[a-z]*" read
# "Marketing 2019 - 2021" and "Junior 2018 - 2020" as month dates); optional
# comma / no space between month and year ("Jan2019", "Jan, 2019"); numeric
# month-year with "." or "-" ("01.2019", "03-2018"); more "present" words and
# range separators ("Till Date", "to date", "onwards", "--", "~", U+2010-2212).
_MONTH = (r"(?:jan(?:uary|vier)?|feb(?:ruary)?|f[ée]v(?:rier)?|mar(?:ch|s)?|apr(?:il)?|avr(?:il)?|may|mai|"
          r"june?|juin|july?|juil(?:let)?|aug(?:ust)?|ao[ûu]t?|sep(?:t(?:ember|embre)?)?|oct(?:ober|obre)?|"
          r"nov(?:ember|embre)?|dec(?:ember)?|d[ée]c(?:embre)?)(?![a-zéû])")
_DATE_ALT = (_MONTH + r"\.?,?\s*\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2}|"
             r"\d{1,2}[/.\-]\d{4}|(?<![\d/.])\d{4}(?!\d|/|-\d{1,2}(?!\d))")
_PRESENT_ALT = (r"present|current(?:ly)?|now|today|ongoing|onwards|till\s+date|to\s+date|till\s+now|until\s+now|"
                r"date|aujourd['’]hui|pr[ée]sent|actuel(?:lement)?|en\s+cours")
_RANGE_SEP = r"\s*(?:--|-|–|—|‐|‑|‒|−|~|to|through|thru|till|until|au|à)\s*"
RANGE_RE = re.compile(
    r"\b(?P<start>" + _DATE_ALT + r")" + _RANGE_SEP + r"(?P<end>" + _DATE_ALT + r"|(?:" + _PRESENT_ALT + r")\b)",
    re.IGNORECASE,
)
_PRESENT_RE = re.compile(r"^(?:" + _PRESENT_ALT + r")$", re.IGNORECASE)
# "Since 2017" / "From Jan 2019" with no end: an open range to the present
SINCE_RE = re.compile(r"\b(?:since|depuis|from)\s+(?P<start>" + _DATE_ALT + r")(?P<end>)(?!\s*(?:-|–|—|to|until|till))",
                      re.IGNORECASE)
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
    if not out:
        for m in SINCE_RE.finditer(text):
            if not _overlaps(m.start(), m.end(), spans) and _year_ok(m.group("start"), as_of_year):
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


_EDU_INST_RE = re.compile(
    r"\b(univ\w*|universit[éeyà]\w*|universidad|college|coll[eè]ge|institute?|institut\w*|school|[ée]cole|"
    r"academy|acad[ée]mie|polytechnic|polytechnique|politecnico|faculty|facult[ée]|campus|conservatoire|"
    r"IIT|NIT|IIM|BITS|MIT|ETH|EPFL|lyc[ée]e|gymnasium|seminary|hochschule)\b",
    re.IGNORECASE,
)
_EDU_DEGREE_RE = re.compile(
    r"\b(bachelor\w*|master\w*|doctor\w*|ph\.?\s?d|mba|bba|bca|mca|b\.?\s?(?:sc|s|a|e|eng|tech|com|ed|arch|pharm)\b\.?|"
    r"m\.?\s?(?:sc|s|a|e|eng|tech|com|ed|phil|arch|pharm)\b\.?|ll\.?[bm]|diploma\w*|associate\w*|certificate|"
    r"licence|license|maîtrise|master\b|dipl[ôo]me|bts|dut|hsc|ssc|a-levels?|high school|matriculation|"
    r"intermediate|degree|honou?rs|graduate|postgraduate|undergraduate|major|minor)",
    re.IGNORECASE,
)
_EDU_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
def _strip_unbalanced(t: str) -> str:
    """Drop a leading "(" / trailing ")" only when it has no partner ("(2019" ->
    "2019"), keeping "Institute (ISI)" and "B.A (Economics)" intact."""
    t = t.strip()
    while t.endswith(")") and t.count(")") > t.count("("):
        t = t[:-1].rstrip()
    while t.startswith("(") and t.count("(") > t.count(")"):
        t = t[1:].lstrip()
    return t


_EDU_DATE_STRIP_RE = re.compile(
    r"(?:\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+|\b\d{1,2}[/.-])?"
    r"\b(?:19|20)\d{2}\b(?:\s*[-\u2013\u2014]\s*(?:present|current|now)\b)?",
    re.IGNORECASE,
)
_EDU_SPLIT_RE = re.compile(r"\s*(?:\||\u2022|\u00b7|\s[\u2013\u2014-]\s|\bat\b|,\s(?=[A-Z]))\s*")


def _is_present(raw: str) -> bool:
    # an EMPTY end comes only from SINCE_RE ("Since 2017"): open to the present
    return raw.strip() == "" or bool(_PRESENT_RE.match(raw.strip()))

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
LOOSE_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}")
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
    if len(_date_cache) > 20000:   # ADR-046: bounded (was a global dict growing forever)
        _date_cache.clear()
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
    m_my = re.fullmatch(r"(\d{1,2})[/.\-](\d{4})", v)
    if m_my:
        try:
            return date(int(m_my.group(2)), int(m_my.group(1)), 1)
        except ValueError:
            return None
    value = re.sub(r"(?i)\bsept\b", "Sep", v.replace(".", "").replace(",", " "))
    value = re.sub(r"(?i)^([a-zéû]+)(\d{4})$", r"\1 \2", value.strip())   # "Jan2019"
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


_NUM_DATE_RE = re.compile(r"^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\s*$")


def _parse_range_pair(start_raw: str, end_raw: Optional[str]):
    """ADR-048: one day/month order for BOTH sides of a numeric range. Each side
    was parsed alone (DMY first), so "12/31/2019 - 01/05/2020" gave 2019-12-31
    (MDY, 31 > 12) and 2020-05-01 (DMY). A side with a component > 12 fixes the
    order for the pair; otherwise DMY as before."""
    ms = _NUM_DATE_RE.match(start_raw or "")
    me = _NUM_DATE_RE.match(end_raw or "") if end_raw else None
    if not (ms and me):
        return (_parse_date_cached(start_raw) if start_raw else None,
                _parse_date_cached(end_raw) if end_raw else None)
    order = "DMY"
    if any(int(m.group(2)) > 12 for m in (ms, me)):
        order = "MDY"

    def build(m):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        d, mo = (a, b) if order == "DMY" else (b, a)
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    return build(ms), build(me)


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


def as_of_from_uploaded_at(uploaded_at) -> Optional[date]:
    """The upload's as_of date (local calendar date of the upload time)."""
    if not uploaded_at:
        return None
    try:
        return datetime.fromtimestamp(uploaded_at).date()
    except Exception:
        return None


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
    blocks: Optional[List[Dict]] = None      # ADR-043 sealed Block records (blocks segmentation)
    name_band: Optional[str] = None          # ADR-043 C4 name band text (-> personal.name)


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
    # ADR-047: same alias rule as section naming (_canonical_for). The loose
    # "starts with an alias" test here made job titles and body lines count as
    # strong heading evidence ("Contact Center Representative").
    canonical = _canonical_for(line.text)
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


# ADR-046 legacy XY-cut guards
COLUMN_MIN_SIDE_SHARE = 0.12
_DATE_SEGMENT_RE = re.compile(
    r"\b(?:19|20)\d{2}\b|\b(?:present|current|now|till date|to date|ongoing)\b|\b\d{1,2}[/.-]\d{2,4}\b",
    re.IGNORECASE,
)


def _margin_heading_like(text: str) -> bool:
    """Short text that is a section heading by alias, or an ALL-CAPS label of
    1-3 words (the first line of a heading stacked over two lines)."""
    t = text.strip().rstrip(":").strip()
    if not t or len(t) > 40:
        return False
    if _canonical_for(t):
        return True
    letters = [c for c in t if c.isalpha()]
    return (len(letters) >= 4 and all(c.isupper() for c in letters) and len(t.split()) <= 3
            and not any(ch.isdigit() for ch in t))


def _build_lines(word_records, cfg) -> List[Line]:
    """Group word_records into Line objects (Phase 0 - multi-column-safe).

    Key improvements over the fixed-10pt-bucket approach:
    - Line grouping uses font-height-relative tolerance (~0.5x median line
      height) so lines with large/small fonts are not spuriously split.
    - Column detection uses XY-cut on whitespace gutters (not a fixed 80pt
      threshold). A gutter must span >=2 visual rows to count as a real
      column boundary, so isolated gaps (e.g. a right-aligned date on the
      same visual line as the entry name) are NOT treated as column breaks.
    - Lines are sorted left-to-right across columns, then top-to-bottom
      within each column; gap_before is tracked per (page, col_id).

    Returns (lines, body_median_size, line_pitch).
    """
    # ------------------------------------------------------------------
    # Step 1: Estimate per-page median line height from word bboxes.
    # ------------------------------------------------------------------
    page_heights: Dict[int, List[float]] = {}
    for wr in word_records:
        page = getattr(wr, "page", 1)
        h = wr.bbox[3] - wr.bbox[1]
        if h > 0:
            page_heights.setdefault(page, []).append(h)

    page_median_height: Dict[int, float] = {}
    for pg, hs in page_heights.items():
        hs_s = sorted(hs)
        page_median_height[pg] = hs_s[len(hs_s) // 2]

    def _line_tol(page: int) -> float:
        """Y-grouping tolerance ~0.5x median line height (clamped 4-20pt)."""
        mh = page_median_height.get(page, 12.0)
        return max(4.0, min(20.0, 0.5 * mh))

    # ------------------------------------------------------------------
    # Step 2: Group words into y-bands using font-height-relative tolerance.
    # We iterate words sorted by y0 and greedily accumulate into the nearest
    # open band; a new band starts when no existing band is within tolerance.
    # ------------------------------------------------------------------
    page_words: Dict[int, List] = {}
    for wr in word_records:
        page_words.setdefault(getattr(wr, "page", 1), []).append(wr)

    # (page, band_representative_y) -> [words]
    raw_bands: Dict[Tuple[int, float], List] = {}
    band_order: List[Tuple[int, float]] = []
    page_band_ys: Dict[int, List[float]] = {}

    _gutter = bool(getattr(cfg, "column_gutter_detection", False))
    for pg in sorted(page_words):
        tol = _line_tol(pg)
        if _gutter:
            # ADR-039 P3-21: group by y-centre, tolerance relative to font height
            wrs_sorted_y = sorted(page_words[pg], key=lambda w: (w.bbox[1] + w.bbox[3]) / 2.0)
        else:
            wrs_sorted_y = sorted(page_words[pg], key=lambda w: w.bbox[1])
        for wr in wrs_sorted_y:
            if _gutter:
                y0 = (wr.bbox[1] + wr.bbox[3]) / 2.0
                tol = max(2.0, 0.5 * (wr.bbox[3] - wr.bbox[1]))
            else:
                y0 = wr.bbox[1]
            matched_key = None
            # ADR-048: bands of this page are created in ascending y (words are
            # visited in ascending y), so the FIRST band within tolerance is found
            # by bisection - the linear scan over every band of every page was
            # quadratic in document size. Same band chosen as before.
            ys = page_band_ys.setdefault(pg, [])
            k = bisect.bisect_left(ys, y0 - tol)
            if k < len(ys) and ys[k] <= y0 + tol:
                matched_key = (pg, ys[k])
            if matched_key is None:
                matched_key = (pg, y0)
                band_order.append(matched_key)
                bisect.insort(ys, y0)
                raw_bands[matched_key] = []
            raw_bands[matched_key].append(wr)

    # ------------------------------------------------------------------
    # Step 3: Detect column boundaries per page via XY-cut.
    # We collect inter-word gaps within the same y-band and treat a midpoint
    # as a "gutter candidate".  A candidate is a real column boundary only
    # when it appears in >=2 distinct y-bands (spanning multiple lines).
    # This prevents a single wide gap (e.g. a right-aligned date on its line)
    # from being misclassified as a column split.
    # ------------------------------------------------------------------
    page_col_breaks: Dict[int, List[float]] = {}
    page_col_regions: Dict[int, List[Tuple[float, float, float]]] = {}

    for pg in sorted(page_words):
        mh = page_median_height.get(pg, 12.0)
        # A real column gutter is wider than 3x line height AND at least 36pt
        min_gutter = max(36.0, 3.0 * mh)

        # Collect gutter representatives from each band.
        # We use the x0 of the RIGHT word (column start) rather than the
        # midpoint, so clustering is robust when the left-column width varies.
        gutter_x0s: List[float] = []
        gap_ys: Dict[float, List[float]] = {}
        right_text: Dict[float, List[str]] = {}
        for bk, bwrs in raw_bands.items():
            if bk[0] != pg:
                continue
            bwrs_x = sorted(bwrs, key=lambda w: w.bbox[0])
            for i in range(1, len(bwrs_x)):
                gap = bwrs_x[i].bbox[0] - bwrs_x[i - 1].bbox[2]
                if gap >= min_gutter:
                    gutter_x0s.append(bwrs_x[i].bbox[0])
                    gap_ys.setdefault(bwrs_x[i].bbox[0], []).append(bk[1])
                    # the band's text right of the gap, up to the next wide gap
                    seg = [bwrs_x[i].text]
                    for j in range(i + 1, len(bwrs_x)):
                        if bwrs_x[j].bbox[0] - bwrs_x[j - 1].bbox[2] >= min_gutter:
                            break
                        seg.append(bwrs_x[j].text)
                    right_text.setdefault(bwrs_x[i].bbox[0], []).append(" ".join(seg))
        page_chars = sum(len(w.text) for w in page_words.get(pg, [])) or 1

        if not gutter_x0s:
            page_col_breaks[pg] = []
            continue

        # Cluster by x0 of right segment with tolerance = min_gutter (generous).
        gutter_x0s.sort()
        clusters: List[List[float]] = [[gutter_x0s[0]]]
        for g in gutter_x0s[1:]:
            if g - clusters[-1][-1] <= min_gutter:
                clusters[-1].append(g)
            else:
                clusters.append([g])

        # Keep only clusters with >=2 occurrences (real column gutter).
        # Break coordinate = minimum x0 of cluster (leftmost column start).
        breaks: List[float] = []
        for cl in clusters:
            if len(cl) < 2:
                continue
            bp = min(cl)
            # ADR-046: right-aligned DATES ("Jan 2019 - Present" on every entry
            # line) repeat at the same x and formed a phantom column, so every
            # date was read after the whole page and no entry got its dates.
            # A real column is (a) not mostly date ranges / years and (b) holds
            # a real share of the page's text on each side.
            segs = [t for x in cl for t in right_text.get(x, [])]
            datey = sum(1 for t in segs if _DATE_SEGMENT_RE.search(t) and len(t.split()) <= 7)
            if segs and datey >= 0.6 * len(segs):
                continue
            right = sum(len(w.text) for w in page_words.get(pg, []) if w.bbox[0] >= bp)
            if right < COLUMN_MIN_SIDE_SHARE * page_chars or page_chars - right < COLUMN_MIN_SIDE_SHARE * page_chars:
                continue
            # ADR-047: a left "column" made of section labels is a heading MARGIN,
            # not a column (reading it first put every heading before every body
            # line). Margin headings are split off their body line instead.
            left_segs = []
            for bk, bwrs in raw_bands.items():
                if bk[0] != pg:
                    continue
                lw = [w for w in sorted(bwrs, key=lambda w: w.bbox[0]) if w.bbox[2] <= bp]
                if lw:
                    left_segs.append(" ".join(w.text for w in lw))
            if left_segs and sum(_margin_heading_like(t) for t in left_segs) >= 0.7 * len(left_segs):
                continue
            breaks.append(bp)
            # ADR-047: LOCAL columns. A gutter that exists only over part of the
            # page (a two-column skills grid inside a one-column resume) splits
            # columns only there; elsewhere the page stays one column.
            ys = [y for x in cl for y in gap_ys.get(x, [])]
            pys = [w.bbox[1] for w in page_words.get(pg, [])]
            p_lo, p_hi = (min(pys), max(pys)) if pys else (0.0, 0.0)
            r_lo, r_hi = min(ys) - 1.5 * mh, max(ys) + 1.5 * mh
            if p_hi > p_lo and (r_hi - r_lo) >= 0.6 * (p_hi - p_lo):
                r_lo, r_hi = float("-inf"), float("inf")
            page_col_regions.setdefault(pg, []).append((bp, r_lo, r_hi))
        page_col_breaks[pg] = sorted(breaks)

    if _gutter:
        # ADR-039 P3-21: columns from vertical whitespace gutters, per page
        from stages.layout_gutters import page_gutter_breaks
        page_col_breaks = page_gutter_breaks(word_records)
        page_col_regions = {pg: [(bp, float("-inf"), float("inf")) for bp in bps]
                            for pg, bps in page_col_breaks.items()}

    # ADR-045: full-width lines (name/title/contact header band) stay whole in
    # column 0 for BOTH column methods; with real word boxes the tail of a
    # header line ("... 81 58") crossed the legacy x0 break and was read into
    # the right-hand column.
    from stages.layout_gutters import spanning_words
    _full_width: set = set()
    for pg, pws in page_words.items():
        _full_width |= spanning_words(pws, page_col_breaks.get(pg, []))

    def _col_id(pg: int, x0: float, y: Optional[float] = None) -> int:
        regs = page_col_regions.get(pg)
        if regs is None:
            return sum(1 for bp in page_col_breaks.get(pg, []) if x0 >= bp)
        return sum(1 for bp, lo, hi in regs if x0 >= bp and (y is None or lo <= y <= hi))

    def _region_anchor(pg: int, y: float) -> float:
        """Reading-order anchor: lines inside a local column region sort as a
        block at the region's top; page-wide columns keep column-major order."""
        for bp, lo, hi in page_col_regions.get(pg, []):
            if lo <= y <= hi:
                return lo
        return y

    # ------------------------------------------------------------------
    # Step 4: Assign each word to (page, y_rep, col_id) and build Lines.
    # Sort order: page asc, col_id asc (left-to-right), y_rep asc.
    # ------------------------------------------------------------------
    line_dict: Dict[Tuple[int, float, int], List] = {}
    for bk, bwrs in raw_bands.items():
        pg, y_rep = bk
        for wr in bwrs:
            if id(wr) in _full_width:
                cid = 0
            else:
                cid = _col_id(pg, (wr.bbox[0] + wr.bbox[2]) / 2.0 if _gutter else wr.bbox[0], y_rep)
            lk = (pg, y_rep, cid)
            line_dict.setdefault(lk, []).append(wr)

    sorted_keys = sorted(line_dict.keys(), key=lambda k: (k[0], _region_anchor(k[0], k[1]), k[2], k[1]))

    lines: List[Line] = []
    # Track prev_y1 per (page, col_id) for per-column gap_before
    prev_y1_map: Dict[Tuple[int, int], float] = {}

    # ADR-047: margin headings. Many resumes put the section heading in a left
    # margin column on the SAME baseline as the first body line ("SKILLS   Python,
    # SQL ..."). Both landed in one line, so the heading was never seen (one
    # scanned real resume lost 5 of 6 sections). A line is split at a wide gap
    # when the words before it look like a heading.
    # x positions where lines start, per page: in a margin-heading layout the
    # body after the gap starts at the SAME x as the other body lines
    line_starts: Dict[int, List[float]] = {}
    for (pg_, _y), bwrs in raw_bands.items():
        if bwrs:
            xs_ = sorted(w.bbox[0] for w in bwrs)
            line_starts.setdefault(pg_, []).append(xs_[0])
            # a band may already hold "HEADING   body": its second segment start counts too
            ws_ = sorted(bwrs, key=lambda w: w.bbox[0])
            for a_, b_ in zip(ws_, ws_[1:]):
                if b_.bbox[0] - a_.bbox[2] >= 18.0:
                    line_starts[pg_].append(b_.bbox[0])
                    break

    def _segments(wrs):
        if len(wrs) < 2:
            return [wrs]
        hts = sorted(max(1.0, w.bbox[3] - w.bbox[1]) for w in wrs)
        min_gap = max(18.0, 2.0 * hts[len(hts) // 2])
        for k in range(1, len(wrs)):
            gap = wrs[k].bbox[0] - wrs[k - 1].bbox[2]
            # two separate OCR text-line boxes on one baseline: OCR already saw a
            # break there, so a smaller gap is enough
            ocr_break = (getattr(wrs[k], "ocr_line", None) is not None
                         and getattr(wrs[k], "ocr_line", None) != getattr(wrs[k - 1], "ocr_line", None))
            if gap < (min(min_gap, max(6.0, 0.8 * hts[len(hts) // 2])) if ocr_break else min_gap):
                continue
            left = " ".join(w.text for w in wrs[:k]).strip()
            # an ALL-CAPS label with no section alias must also look emphasised
            # (bold / larger than the rest of the line): a grid of capitalised
            # skill names ("PYTHON    SQL") is not a heading margin
            emphasised = any(getattr(w, "bold", False) for w in wrs[:k]) or (
                max((w.size or 0) for w in wrs[:k]) > 1.1 * max(1e-6, max((w.size or 0) for w in wrs[k:])))
            rx = wrs[k].bbox[0]
            aligned = sum(1 for x in line_starts.get(getattr(wrs[k], "page", 0), []) if abs(x - rx) <= 6.0)
            if _margin_heading_like(left) and (_canonical_for(left) or emphasised) and aligned >= 4:
                return [wrs[:k], wrs[k:]]
            return [wrs]
        return [wrs]

    split_keys = []
    for key in sorted_keys:
        for seg_i, seg in enumerate(_segments(sorted(line_dict[key], key=lambda w: round(w.bbox[0])))):
            split_keys.append((key, seg))

    for key, wrs in split_keys:
        pg, y_rep, col_id = key

        text_parts = [w.text for w in wrs if w.text.strip()]
        text = " ".join(text_parts)

        x0 = min(w.bbox[0] for w in wrs)
        y0 = min(w.bbox[1] for w in wrs)
        x1 = max(w.bbox[2] for w in wrs)
        y1 = max(w.bbox[3] for w in wrs)
        bbox = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]

        sizes = [w.size for w in wrs if w.size is not None]
        size_max = max(sizes) if sizes else None
        size_median = sorted(sizes)[len(sizes) // 2] if sizes else None

        bold_count = sum(1 for w in wrs if w.bold)
        bold_ratio = bold_count / len(wrs) if wrs else None

        alpha_chars = [c for c in text if c.isalpha()]
        caps_ratio = (
            sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars)
            if alpha_chars else None
        )

        col_key = (pg, col_id)
        gap_before = None
        if col_key in prev_y1_map:
            gap_before = round(y0 - prev_y1_map[col_key], 1)
        prev_y1_map[col_key] = y1

        lines.append(Line(
            text=text,
            bbox=bbox,
            size_max=size_max,
            size_median=size_median,
            bold_ratio=bold_ratio,
            caps_ratio=caps_ratio,
            x0=round(x0, 1),
            gap_before=gap_before,
            page=pg,
            word_ids=[w.word_id for w in wrs],
        ))

    # ------------------------------------------------------------------
    # Step 5: Compute line_pitch and body_median_size.
    # line_pitch = median delta-y per (page, col_id).
    # ------------------------------------------------------------------
    col_y_positions: Dict[Tuple[int, int], List[float]] = {}
    for lk in sorted_keys:
        pg, y_rep, cid = lk
        col_y_positions.setdefault((pg, cid), []).append(y_rep)

    line_pitches: List[float] = []
    for (pg, cid), ys in col_y_positions.items():
        if len(ys) >= 2:
            ys_s = sorted(ys)
            deltas = [
                ys_s[i] - ys_s[i - 1]
                for i in range(1, len(ys_s))
                if ys_s[i] - ys_s[i - 1] > 0
            ]
            if deltas:
                line_pitches.append(sorted(deltas)[len(deltas) // 2])

    line_pitch = sorted(line_pitches)[len(line_pitches) // 2] if line_pitches else 12.0

    all_sizes = [ln.size_median for ln in lines if ln.size_median is not None]
    body_median_size = sorted(all_sizes)[len(all_sizes) // 2] if all_sizes else None

    return lines, body_median_size, line_pitch


FURNITURE_Y_TOL = 4.0  # pt: running headers / footers / watermarks repeat at the same y


def _classify_lines(lines: List[Line], body_median_size: Optional[float], cfg) -> List[Line]:
    """Classify each line as HEADING, BODY, LIST_ITEM, or PAGE_FURNITURE."""
    # First pass: detect headings
    for line in lines:
        if _is_heading_line(line, body_median_size, cfg):
            line.line_class = "HEADING"

    # Second pass: detect PAGE_FURNITURE (same text at same position on >= 2 pages)
    from collections import Counter, defaultdict
    # ADR-045: "same position" means same x AND same y (within FURNITURE_Y_TOL);
    # comparing x only turned a body line repeated on another page (e.g. the
    # same bullet "- Automated test suites" in two jobs) into furniture.
    text_pos: Dict[Tuple[str, int], List[Tuple[int, float]]] = defaultdict(list)
    for line in lines:
        key = (line.text.strip().lower(), round(line.x0 or 0))
        text_pos[key].append((line.page, float(line.bbox[1]) if line.bbox else 0.0))

    for line in lines:
        key = (line.text.strip().lower(), round(line.x0 or 0))
        y = float(line.bbox[1]) if line.bbox else 0.0
        pages = {pg for pg, yy in text_pos[key] if abs(yy - y) <= FURNITURE_Y_TOL}
        if len(pages) >= 2:
            line.line_class = "PAGE_FURNITURE"

    # Third pass: detect LIST_ITEM (lines starting with bullet/number/dash)
    list_marker_re = re.compile(r"^[\d\)\.\-]\s+|^[\u2022\u2013\u2014]\s+")
    for line in lines:
        if line.line_class == "HEADING" or line.line_class == "PAGE_FURNITURE":
            continue
        if list_marker_re.match(line.text.strip()):
            line.line_class = "LIST_ITEM"

    return lines


# ADR-046: an alias followed by ANY words used to open a section, so job titles
# and body lines became headings ("Contact Center Representative" -> contact,
# "Education Coordinator" -> education, "Experience with SQL Server" ->
# experience). After an alias only these words (or another alias) may follow.
_HEADING_SUFFIX_OK = {
    "history", "summary", "details", "information", "info", "overview", "profile", "section",
    "highlights", "background", "record", "list", "and achievements", "& achievements",
}
_FUZZY_ALIASES = [a for a in _ALIAS_TO_CANONICAL if len(a) >= 5]
ROLE_WORDS = frozenset("""
engineer developer manager analyst representative specialist coordinator assistant supervisor clerk accountant
teacher nurse consultant director officer intern associate administrator technician designer architect lead head
executive agent advisor adviser trainer instructor professor lecturer scientist researcher operator cashier driver
chef cook attorney lawyer paralegal auditor controller president vp founder co-founder owner therapist pharmacist
physician doctor counselor counsellor recruiter editor writer planner buyer merchandiser banker teller underwriter
adjuster inspector mechanic electrician carpenter worker laborer labourer helper aide volunteer tutor mentor fellow
trainee apprentice programmer tester estimator surveyor dispatcher secretary receptionist bookkeeper strategist
partner principal chief cto ceo cfo coo cio member host server bartender stylist photographer producer
ingenieur ingénieur développeur developpeur responsable stagiaire chargé chargée directeur directrice analyste
technicien technicienne assistante comptable enseignant enseignante professeur consultante commercial alternant
""".split())
_FORMAT_CHARS_RE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def _norm_heading(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKC", str(text or "")).replace("\u00a0", " ")
    t = _FORMAT_CHARS_RE.sub("", t)
    return re.sub(r"\s+", " ", t).strip().lower().rstrip(":").strip()


def _canonical_for(text: str, allow_contains: bool = False) -> Optional[str]:
    """Map a heading text to its canonical section name.

    Exact alias match; alias + an allowed suffix ("Work History Details",
    "Education & Training"); with allow_contains (typography HEADING lines
    only) also a whole-word alias inside a short heading that is not a job
    title ("Technical Skills & Tools" -> skills). Text is NFKC-normalised and
    stripped of zero-width / bidi characters first (ADR-046).
    """
    text_l = _norm_heading(text)
    if not text_l:
        return None
    canonical = _ALIAS_TO_CANONICAL.get(text_l)
    if canonical:
        return canonical
    words = set(re.findall(r"[a-z\-]+", text_l))
    if words & ROLE_WORDS:
        return None   # a job title ("Education Coordinator", "Skills Trainer")
    for alias in sorted(_ALIAS_TO_CANONICAL, key=len, reverse=True):
        if not text_l.startswith(alias + " "):
            continue
        rest = text_l[len(alias) + 1:].strip()
        if (rest in _HEADING_SUFFIX_OK or _ALIAS_TO_CANONICAL.get(rest)
                or re.fullmatch(r"(?:&|and|/)\s*(.+)", rest) and (
                    _ALIAS_TO_CANONICAL.get(re.sub(r"^(?:&|and|/)\s*", "", rest))
                    or len(rest.split()) <= 3)
                or re.fullmatch(r"\(.*\)", rest)):
            return _ALIAS_TO_CANONICAL[alias]
        break
    if allow_contains and len(text_l) <= 40 and len(text_l.split()) <= 5:
        # Longest alias first so "work experience" wins over "experience".
        for alias in sorted(_ALIAS_TO_CANONICAL, key=len, reverse=True):
            m = re.search(r"\b" + re.escape(alias) + r"\b", text_l)
            # an alias at the START was already judged by the suffix rule above
            # ("Requirements Analysis" is a skill line, not a heading)
            if m and m.start() > 0:
                return _ALIAS_TO_CANONICAL[alias]
    return _fuzzy_alias(text_l)


def _fuzzy_alias(text_l: str) -> Optional[str]:
    """ADR-047: OCR misreads headings ("EXPERlENCE", "Educat1on", "SKILLS:" with
    a stray mark). A short line (<= 4 words, >= 5 letters) within ratio 88 of an
    alias of >= 5 letters maps to it. Exact matching above always wins."""
    from rapidfuzz import fuzz, process
    t = re.sub(r"[^a-zà-ÿ& ]+", "", text_l.replace("1", "i").replace("0", "o")).strip()
    if len(t) < 5 or len(t.split()) > 4:
        return None
    hit = _ALIAS_TO_CANONICAL.get(t)
    if hit:
        return hit
    best = process.extractOne(t, _FUZZY_ALIASES, scorer=fuzz.ratio, score_cutoff=88)
    return _ALIAS_TO_CANONICAL[best[0]] if best else None


_HEADING_SMALL_WORDS = {"of", "and", "&", "in", "for", "the", "to", "at", "on", "de", "et", "des", "du", "la", "le"}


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
    # ADR-047: a heading reads like one - it starts with a capital, most of its
    # words are capitalised and it is not a list. OCR size / bold are estimates
    # (line height, ink density), so lowercase body fragments and comma lists
    # ("Python, SQL, Excel") were promoted to headings on scanned resumes.
    words = [w for w in re.findall(r"[^\W\d_][\w'&/-]*", text)]
    if not words or not words[0][0].isupper() or text.count(",") > 1:
        return False
    if sum(1 for w in words if w[0].isupper() or w.lower() in _HEADING_SMALL_WORDS) < 0.75 * len(words):
        return False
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


_NAME_WORD_RE = re.compile(r"^(?:[A-ZÀ-Ý][a-zà-ÿ]*(?:['’\-][A-ZÀ-Ý]?[a-zà-ÿ]+)*(?:[A-ZÀ-Ý][a-zà-ÿ]+)?\.?|[A-ZÀ-Ý][A-ZÀ-Ý'’\-]+)$")
_NAME_STOP = {"curriculum", "vitae", "resume", "résumé", "cv", "page", "contact", "profile"}


def _name_like(text: str) -> bool:
    words = text.replace(",", " ").split()
    if not 2 <= len(words) <= 5 or any(ch.isdigit() for ch in text) or "@" in text:
        return False
    if not all(_NAME_WORD_RE.match(w) for w in words):
        return False
    if sum(len(w.strip(".")) > 1 for w in words) < 2:
        return False
    low = {w.lower().strip(".") for w in words}
    if low & (ROLE_WORDS | _ORG_WORDS | _NAME_STOP | _SENIORITY):
        return False
    return _canonical_for(text) is None and not URL_RE.search(text)


def _name_prefix(text: str) -> str:
    """Leading name-shaped words of a line that continues with other content."""
    out = []
    for tok in text.split():
        if any(ch.isdigit() for ch in tok) or "@" in tok or tok in ("|", "\u2022", "-", "\u2013", "\u2014", "/", ":"):
            break
        out.append(tok.rstrip(",|:;"))
        if tok.endswith((",", "|", ":", ";")) or len(out) == 4:
            break
    return " ".join(out)


_LIST_SECTIONS = {"skills", "languages", "interests", "certifications"}
_ENTRY_SECTIONS = {"experience", "education", "projects", "volunteering", "certifications", "awards",
                   "publications"}


def _entry_header_like(text: str, lines: List[Line], i: int) -> bool:
    # section headings practically never carry a separator or a comma
    # ("Wells Fargo - Dallas, TX", "Acme | Analyst")
    if re.search(r"\s[-\u2013\u2014|]\s?|[-\u2013\u2014|]\s|,", text):
        return True
    words = set(re.findall(r"[a-z][a-z\-]*", text.lower()))
    if words & (ROLE_WORDS | _SENIORITY | _ORG_WORDS):
        return True
    if _EDU_DEGREE_RE.search(text) or _EDU_INST_RE.search(text):
        return True
    for ln in lines[i + 1:i + 4]:
        if range_matches(ln.text) or _DATE_SEGMENT_RE.search(ln.text or ""):
            return True
    return False


def _segment_sections_blocks(lines: List[Line], cfg, line_pitch: Optional[float], word_records):
    """ADR-043 C1-C5: layout blocks -> per-document heading styles -> sections
    with levels and parents. Returns (sections, rule_flags, block records, name text)."""
    from stages.layout_blocks import (
        merge_letter_spacing, build_blocks, name_band, heading_styles, style_of,
        classify_heading, _is_heading_shaped,
    )
    by_id = {w.word_id: w for w in word_records}
    pitch = line_pitch if line_pitch and line_pitch > 0 else 12.0
    merge_letter_spacing(lines, by_id)
    blocks = build_blocks(lines, by_id, pitch)
    name_idx = set(name_band(lines, _canonical_for))
    levels = heading_styles(lines, blocks, _canonical_for, name_idx)
    block_of = {li: b for b in blocks for li in b.line_ids}
    starts = {b.line_ids[0] for b in blocks}

    heading: Dict[int, int] = {}
    for i, ln in enumerate(lines):
        if i in name_idx or ln.line_class == "PAGE_FURNITURE" or not _is_heading_shaped(ln):
            continue
        st = style_of(ln)
        if i in starts and st in levels:
            heading[i] = levels[st]
        elif _canonical_for(ln.text) is not None and len(ln.text.split()) <= 4:
            heading[i] = 1
    # wrapped headings: same style, same level, gap < 0.6 x pitch
    cont: Dict[int, int] = {}  # continuation line -> first heading line
    for i in sorted(heading):
        if i in cont:
            continue
        j = i + 1
        while (j in heading and lines[j].page == lines[i].page and heading[j] == heading[i]
               and style_of(lines[j]) == style_of(lines[i])
               and (lines[j].gap_before if lines[j].gap_before is not None else 99.0) < 0.6 * pitch):
            cont[j] = i
            j += 1

    sections: List[SchemaSection] = []
    rule_flags: List[str] = []
    current: Optional[SchemaSection] = None
    current_l1: Optional[SchemaSection] = None

    def _add_line(sec: SchemaSection, ln: Line, i: int) -> None:
        sec.text = (sec.text + "\n" + ln.text) if sec.text else ln.text
        sec.end_line = i
        sec.page_end = ln.page
        sec.word_ids.extend(ln.word_ids)
        if ln.bbox:
            sec.bbox = list(ln.bbox) if not sec.bbox else [min(sec.bbox[0], ln.bbox[0]), min(sec.bbox[1], ln.bbox[1]),
                                                            max(sec.bbox[2], ln.bbox[2]), max(sec.bbox[3], ln.bbox[3])]
        b = block_of.get(i)
        if b is not None and b.block_id not in sec.block_ids:
            sec.block_ids.append(b.block_id)

    for i, ln in enumerate(lines):
        if ln.line_class == "PAGE_FURNITURE":
            continue
        if i in cont:
            first = cont[i]
            if current is not None and current.start_line == first:
                current.heading = (current.heading or "") + "\n" + ln.text
                _add_line(current, ln, i)
            continue
        if i in heading:
            parts = [ln.text] + [lines[j].text for j in sorted(cont) if cont[j] == i]
            full = " ".join(parts)
            label, method, conf = classify_heading(full, _ALIAS_TO_CANONICAL, _canonical_for)
            level = heading[i]
            # ADR-047: inside Experience / Education / Projects ..., a heading
            # with no section alias that reads like an ENTRY header (job title,
            # employer, degree, or followed by a date within 3 lines) is a child
            # of that section, not a new section: bold / caps job titles split
            # Experience into "other" sections on real resumes.
            if (label == "other" and level == 1 and current_l1 is not None
                    and current_l1.name in _ENTRY_SECTIONS and _entry_header_like(full, lines, i)):
                level = 2
            # a short no-alias "heading" inside a LIST section (a skill name or
            # a category such as "Technical") is a sub-heading of that list
            elif (label == "other" and level == 1 and current_l1 is not None
                    and current_l1.name in _LIST_SECTIONS and len(full.split()) <= 4):
                level = 2
            parent = None
            if level == 2 and current_l1 is not None:
                parent = current_l1
            if level == 2 and parent is None:
                level = 1
            if parent is not None and label == "other":
                label = parent.name
            if current is not None:
                sections.append(current)
            current = SchemaSection(
                name=label, text=ln.text, start_line=i, end_line=i,
                heading_line_id=ln.word_ids[0] if ln.word_ids else None, line_class="HEADING",
                word_ids=list(ln.word_ids), bbox=list(ln.bbox) if ln.bbox else [],
                section_id=f"s{len(sections)}", heading=ln.text, level=level,
                parent_id=parent.section_id if parent else None, page_start=ln.page, page_end=ln.page,
                block_ids=[block_of[i].block_id] if i in block_of else [], detection_method=method,
                confidence=conf, validation_status="validated" if method in ("alias", "contains") else "unvalidated",
            )
            if level == 1:
                current_l1 = current
            continue
        if current is None:
            current = SchemaSection(
                name="contact", text="", start_line=i, end_line=i, heading_line_id=None, line_class="BODY",
                section_id="s0", heading=None, level=1, parent_id=None, page_start=ln.page, page_end=ln.page,
                block_ids=[], detection_method="header", confidence=1.0, validation_status="validated",
            )
            current_l1 = current
        _add_line(current, ln, i)
    if current is not None:
        sections.append(current)
    for k, sec in enumerate(sections):  # stable ids in document order
        old = sec.section_id
        sec.section_id = f"s{k}"
        for other in sections:
            if other.parent_id == old:
                other.parent_id = f"_tmp{k}"
    for sec in sections:
        if sec.parent_id and sec.parent_id.startswith("_tmp"):
            sec.parent_id = "s" + sec.parent_id[4:]

    seen = set()
    for sec in sections:
        if sec.level == 1 and sec.name not in ("other", "contact"):
            if sec.name in seen:
                rule_flags.append(RULE_R2)
            seen.add(sec.name)
        if sec.line_class == "HEADING" and sec.end_line == sec.start_line + (sec.heading or "").count("\n"):
            rule_flags.append(RULE_R3)
    rule_flags = list(dict.fromkeys(rule_flags))
    name_text = " ".join(lines[i].text.strip() for i in sorted(name_idx)) or None
    return sections, rule_flags, [b.record() for b in blocks], name_text



# ---- ADR-046 experience-entry helpers -------------------------------------
_SENIORITY = {"senior", "sr", "junior", "jr", "lead", "head", "principal", "chief", "staff", "assistant",
              "associate", "deputy", "vice", "trainee", "intern", "graduate"}
_ORG_WORDS = {"inc", "ltd", "llc", "llp", "corp", "corporation", "company", "co", "group", "bank", "university",
              "college", "school", "institute", "hospital", "clinic", "department", "dept", "labs", "lab",
              "systems", "solutions", "services", "technologies", "technology", "tech", "software", "consulting",
              "pvt", "gmbh", "sa", "sas", "sarl", "ag", "plc", "bv", "foundation", "agency", "studio", "partners",
              "holdings", "industries", "enterprises", "international", "global", "limited", "ministry", "council",
              "authority", "academy", "center", "centre", "restaurant", "hotel", "store", "stores", "network",
              "media", "airlines", "motors", "pharma", "pharmaceuticals", "association", "organization",
              "organisation", "society", "office", "firm", "county", "city", "state", "government", "army",
              "navy", "force", "church", "district", "club", "university's"}
_TECH_LABEL_RE = re.compile(r"^(tech(nologies|nology)?|tech stack|stack|tools( used)?|environment|languages|"
                            r"skills used|technologies used)\s*:", re.IGNORECASE)
_DOT_TECH_RE = re.compile(r"[·]")
_LOCATION_RE = re.compile(r"^(?:[A-Z][\w.'\-]*\s?){1,3},\s*(?:[A-Z]{2}|" + "|".join([
    "USA", "United States", "UK", "United Kingdom", "India", "France", "Germany", "Canada", "Australia", "Spain",
    "Italy", "Netherlands", "Belgium", "Switzerland", "Ireland", "Singapore", "China", "Japan", "Brazil", "Mexico",
    "Bangladesh", "Pakistan", "Nigeria", "Kenya", "South Africa", "UAE", "Morocco", "Tunisia", "Algeria", "Portugal",
    "Poland", "Sweden", "Norway", "Denmark", "Finland", "Austria", "State"]) + r")$")
_PLACEHOLDERS_RE = re.compile(r"\bcity\s*,\s*state\b", re.IGNORECASE)
# ADR-047: OCR often drops one space around a dash ("Acme Inc. -Austin, TX");
# a dash with whitespace on EITHER side separates, "Coca-Cola" does not
_ENTRY_SPLIT_RE = re.compile(r"\s*(?:\||\u2022|\u00b7|\s[\u2013\u2014-]|[\u2013\u2014-]\s|\s+at\s+|\s+@\s+)\s*")


def _looks_like_header(text: str) -> bool:
    t = text.strip()
    return bool(t) and len(t.split()) <= 12 and not t.endswith((".", ";")) and not t.startswith(_BULLETS)


def _role_score(seg: str) -> int:
    words = set(re.findall(r"[a-z][a-z\-]*", seg.lower()))
    return 2 * bool(words & ROLE_WORDS) + bool(words & _SENIORITY)


def _org_score(seg: str) -> int:
    words = set(re.findall(r"[a-z][a-z'\-]*", seg.lower()))
    acronym = bool(re.search(r"\b[A-Z]{2,}\b", seg)) and not seg.isupper()
    return 2 * bool(words & _ORG_WORDS) + acronym


def _assign_role_org(pieces: List[str]):
    """(role, org) from header pieces (lines / text around the date)."""
    segs: List[str] = []
    for p in pieces:
        p = _PLACEHOLDERS_RE.sub(" ", p)
        # anonymised datasets write the employer as the literal "Company Name"
        p = re.sub(r"(?i)\s*\bcompany name\b\s*", " | Company Name | ", p)
        for part in _ENTRY_SPLIT_RE.split(p):
            part = part.strip(" ,;:|-\u2013\u2014()")
            if not part:
                continue
            if _LOCATION_RE.match(part) or part.lower() in ("city, state", "remote"):
                continue   # "Austin, TX" / "City, State"
            if "," in part:
                head, tail = part.split(",", 1)
                if _LOCATION_RE.match(tail.strip()) or tail.strip().lower() in ("city, state", "remote"):
                    part = head.strip()
                elif _role_score(head) and not _role_score(tail):
                    segs.extend([head.strip(), tail.strip()])
                    continue
                elif _role_score(tail) and not _role_score(head):
                    segs.extend([head.strip(), tail.strip()])
                    continue
            if part:
                segs.append(part)
    # ADR-047: a body sentence is neither a title nor an employer
    segs = [x for x in segs if not (x[:1].islower() and len(x.split()) >= 3) and len(x.split()) <= 10]
    if not segs:
        return None, None
    role = org = None
    ranked = sorted(segs, key=lambda x: -_role_score(x))
    if _role_score(ranked[0]) > 0:
        role = ranked[0]
    rest = [x for x in segs if x is not role]
    org_c = sorted(rest, key=lambda x: -_org_score(x))
    if org_c and _org_score(org_c[0]) > 0:
        org = org_c[0]
    elif rest:
        org = rest[0] if role else (rest[0] if len(rest) == 1 and len(segs) > 1 else None)
    if role is None and org is None:
        # no lexical cue: the conventional "Org | Role" order
        org = segs[0]
        role = segs[1] if len(segs) > 1 else None
    elif role is None and len(rest) > 1:
        role = next((x for x in rest if x is not org), None)
    return role, org


# ADR-047: + glyphs OCR returns for bullets on scans (Ø, ➢, ❖, ■, ►, »)
_BULLETS = ('•', '-', '*', '●', '◦', '▪', '–', 'Ø', '➢', '❖', '■', '►', '»', '▸', '✓', '✔', '◆', '·')
_BULLET_CHARS = '•-*●◦▪–Ø➢❖■►»▸✓✔◆·'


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

    Phase 1 — line-driven:
    - Entry detection uses line_class (HEADING/LIST_ITEM) and typography cues
      in addition to same-line date ranges, so multi-line entries (org on
      one line, date on the next) are captured correctly.
    - Dates support "Jan 2026 – Mar 2026", "Jan 2026 Mar 2026", "Present";
      a date-only line binds to the preceding header line.
    - tech = line containing "·" bullet (dot-separated tech list);
      achievements = action-verb bullets; work = other LIST_ITEM lines.
    - Projects: new entry at every header/link line; ALL projects captured;
      tagline extracted after em-dash/pipe separator; tech from "·" line.
    - Education/certifications split on bullet markers (•/-) only.
    - Phone: longest digit run not inside email/date/URL span.
    - Title = second contact line (after name) without contact data.
    - len<80 title limit removed (project names can be longer).
    """
    import re as _re
    from collections import defaultdict

    index = WordIndex(word_records)
    content = ContentTree()

    # Build a fast section-name -> list-of-Line lookup for the line-driven path.
    # We map each line to the section it belongs to by comparing line indices to
    # section start/end line ranges.
    section_line_map: Dict[str, List[Line]] = defaultdict(list)
    if lines:
        # Build (section, start_line, end_line) list
        sec_ranges = [(s, s.start_line, s.end_line) for s in sections]
        # ADR-043: heading lines of block-segmented sections (incl. child
        # sub-sections and wrapped continuation lines) are never body lines
        heading_lines: Set[int] = set()
        for sec in sections:
            if getattr(sec, "level", 1) == 1 and sec.line_class == "HEADING":
                n = 1 + (sec.heading or "").count("\n")
                heading_lines.update(range(sec.start_line, sec.start_line + n))
        for li, ln in enumerate(lines):
            if li in heading_lines:
                continue
            for sec, sl, el in sec_ranges:
                if sl <= li <= el:
                    section_line_map[sec.name].append(ln)
                    break

    def _sec_lines(name: str) -> List[Line]:
        """Lines belonging to the named section (excluding the heading line)."""
        sl = section_line_map.get(name, [])
        sec = next((s for s in sections if s.name == name), None)
        if sec and sl:
            # Drop the first line if it IS the section heading
            first = sl[0]
            if _canonical_for(first.text) == name:
                sl = sl[1:]
        return sl

    # ------------------------------------------------------------------
    # Helper: extract date range from a line's text; supports:
    #   "Jan 2026 – Mar 2026", "Jan 2026 Mar 2026", "Present"
    # Returns (start_iso, end_iso, is_present, raw) or None.
    # ------------------------------------------------------------------
    _SPACED_RANGE_RE = _re.compile(
        r'\b(?P<start>' + _DATE_ALT + r')\s+(?P<end>' + _DATE_ALT + r'|(?:' + _PRESENT_ALT + r')\b)',
        _re.IGNORECASE,
    )

    def _extract_date(text: str):
        """Return (start_iso, end_iso, is_present, raw) or None."""
        m = _first_range(text, as_of_year)
        if m is None:
            # Try spaced range (no dash/to separator)
            m = _SPACED_RANGE_RE.search(text)
            if m is None:
                return None
        try:
            start_raw = m.group("start") if hasattr(m, "groupdict") and "start" in m.groupdict() else m.group(1)
            end_raw   = m.group("end")   if hasattr(m, "groupdict") and "end"   in m.groupdict() else m.group(2)
        except (IndexError, AttributeError):
            return None
        is_present = _is_present(end_raw)
        start_dt, end_dt = _parse_range_pair(start_raw, None if is_present else end_raw)
        return (
            start_dt.isoformat() if start_dt else None,
            end_dt.isoformat() if end_dt else None,
            is_present,
            m.group(0),
        )

    # True if a line's text looks like a date-only line
    def _is_date_only(text: str) -> bool:
        t = text.strip()
        if not t:
            return False
        di = _extract_date(t)
        if di is None:
            return False
        # The whole line is consumed by the date range
        raw = di[3]
        return len(raw.strip()) >= len(t.strip()) * 0.75

    # True if a line is a header/entry start (HEADING class, or bold/large)
    def _is_entry_header(ln: Line, body_size: Optional[float]) -> bool:
        if ln.line_class == "HEADING":
            return True
        if ln.bold_ratio is not None and ln.bold_ratio >= 0.6:
            return True
        if (ln.size_max is not None and body_size and
                ln.size_max >= 1.15 * body_size):
            return True
        return False

    # Compute body_size from lines
    _all_sz = [ln.size_median for ln in lines if ln.size_median is not None]
    _body_sz: Optional[float] = sorted(_all_sz)[len(_all_sz) // 2] if _all_sz else None

    # Dot/bullet separator for tech lines (e.g. "Python · Django · React")
    _DOT_TECH_RE = _re.compile(r'[·]')  # ADR-046: '•' is a bullet, not a tech separator
    # Role keywords
    _ROLE_KW = _re.compile(
        r'\b(engineer|developer|analyst|manager|lead|architect|designer|'
        r'scientist|consultant|director|officer|intern|associate|senior|junior)\b',
        _re.IGNORECASE,
    )

    def _split_tech(text: str) -> List[str]:
        """Split a tech line on ·, •, comma, semicolon."""
        # Remove a leading label like "Technologies:" or "Tech Stack:"
        text = _re.sub(r'^[A-Za-z /&]+:\s*', '', text).strip()
        parts = _re.split(r'[·•,;]+', text)
        return [p.strip().strip('- ') for p in parts if p.strip()]

    # ------------------------------------------------------------------
    # Personal info
    # ------------------------------------------------------------------
    contact_section = next((s for s in sections if s.name == "contact"), None)
    # ADR-047: the name is the LARGEST name-shaped text near the top - a whole
    # line, or the leading words of a line that goes on with an address / title
    # ("Jane Doe  123 Main St." on one OCR line). Middle initials, hyphens and
    # apostrophes are allowed; job titles and section headings are not names.
    body = _section_body_lines(contact_section) if contact_section else []
    # the TOP of the first page by position (reading order may put a right-hand
    # header column after the whole left column)
    _p0 = min((ln.page for ln in lines), default=0)
    top = sorted((ln for ln in lines if ln.page == _p0 and ln.bbox), key=lambda ln: (ln.bbox[1], ln.bbox[0]))[:12]
    cands: List[Tuple[float, int, str]] = []
    for order, ln in enumerate(top):
        for cand in (ln.text.strip(), _name_prefix(ln.text)):
            if cand and _name_like(cand):
                cands.append((float(ln.size_max or 0.0), -order, cand))
                break
        # a name set on two stacked lines ("JANE" / "DOE") in the same large type
        if order + 1 < len(top):
            nx = top[order + 1]
            if (len(ln.text.split()) == 1 and len(nx.text.split()) <= 2 and ln.size_max and nx.size_max
                    and abs(ln.size_max - nx.size_max) <= 0.15 * ln.size_max):
                joined = f"{ln.text.strip()} {nx.text.strip()}"
                if _name_like(joined):
                    cands.append((float(ln.size_max), -order + 0.5, joined))
    if not cands:
        for order, cand in enumerate(body[:4]):
            for c in (cand, _name_prefix(cand)):
                if c and _name_like(c):
                    cands.append((0.0, -order, c))
                    break
    if cands:
        best = max(cands)[2]
        content.personal.name = best
        # Title: next short non-contact line after the name in the contact block
        if best in body:
            idx = body.index(best)
            for nxt in body[idx + 1: idx + 4]:
                if ("@" not in nxt and not URL_RE.search(nxt) and not _is_date_only(nxt) and nxt.split()
                        and not nxt[0].isdigit()):
                    content.personal.title = nxt
                    break

    # Phone: longest digit-run NOT inside email/date/URL span
    _contact_text = contact_section.text if contact_section else ""
    _nd = non_date_spans(_contact_text)
    best_phone: Optional[str] = None
    best_len = 0
    for ps, pe in phone_spans(_contact_text):
        if _overlaps(ps, pe, _nd):
            continue
        cand = _contact_text[ps:pe].strip()
        digits = sum(c.isdigit() for c in cand)
        if digits > best_len:
            best_len = digits
            best_phone = cand
    if best_phone:
        content.personal.phone = best_phone

    # Location: first line in contact that looks like "City, State" or "City, Country"
    if contact_section:
        for ln_text in _section_body_lines(contact_section):
            ln_text = ln_text.strip()
            # city/state pattern: 2-3 words, comma, may include digits for ZIP
            if (
                _re.search(r'[A-Za-z]+,\s*[A-Za-z]', ln_text)
                and "@" not in ln_text
                and not URL_RE.search(ln_text)
                and len(ln_text) <= 60
            ):
                content.personal.location = ln_text
                break

    # Populate email/links from fields
    for f in fields:
        if f.name == "email" and not content.personal.email:
            content.personal.email = f.value
        elif f.name in ("linkedin", "github", "url"):
            if f.value not in content.personal.links:
                content.personal.links.append(f.value)
        elif f.name == "location" and not content.personal.location:
            content.personal.location = f.value
        elif f.name == "phone" and not content.personal.phone:
            content.personal.phone = f.value

    # ------------------------------------------------------------------
    # Skills
    # ------------------------------------------------------------------
    # ADR-046: CVs often repeat "Skills" (summary at the top, full list at the
    # end); every skills section is read, not only the first
    skills_sections = [s for s in sections if s.name == "skills"]
    if skills_sections:
        current_category = "Technical Skills"

        def _add_skill(category: str, item: str) -> None:
            item = item.strip().strip("•●◦▪*-·Ø➢❖■►»\u2212").strip().rstrip(".").strip()
            if not item:
                return
            cat = next((c for c in content.skills if c.category == category), None)
            if not cat:
                cat = SkillCategory(category=category)
                content.skills.append(cat)
            if item not in cat.items:
                cat.items.append(item)

        for sline in (l for sec in skills_sections for l in _section_body_lines(sec)):
            sline = _re.sub(r"^(?:[.\u2212Ø➢❖■►»]\s+)+", "", sline.lstrip("•●◦▪*-· ")).strip()
            if not sline:
                continue
            m_cat = _re.match(r"^([A-Za-z][A-Za-z /&+.-]{0,30}):\s*(.*)$", sline)
            if m_cat:
                current_category = m_cat.group(1).strip()
                rest = m_cat.group(2)
                for item in _re.split(r"[,;|•◦▪]+", rest):
                    _add_skill(current_category, item)
            else:
                for item in _re.split(r"\s*[,;|•◦▪]+\s*", sline):
                    _add_skill(current_category, item)

    # ------------------------------------------------------------------
    # Experience (line-driven)
    # ------------------------------------------------------------------
    exp_lines = _sec_lines("experience")
    if exp_lines:
        # ADR-046 rewrite. Before: an entry was created only on a date line,
        # role/org came only from text BEFORE the date (or a bold pending line)
        # and were assigned by position (parts[0]=org, parts[1]=role), so
        #   * date-first layouts ("01/2008 to 02/2013" then "Title Company")
        #     and "2019 - 2021 | Engineer, Acme" lost role and org,
        #   * "Software Engineer, Acme Corp" gave org="Software Engineer",
        #   * a non-bold title / org line was dropped into the previous job.
        # Now: the 1-2 short non-bullet lines before a date line and the text
        # after the date are candidates; role vs org is decided by a role /
        # organisation lexicon; a date-first entry takes its header from the
        # next non-bullet lines.
        current_entry: Optional[ExperienceEntry] = None
        header_buf: List[Line] = []
        awaiting = 0          # date-first entry: how many following lines may still be its header

        def _flush_exp() -> None:
            nonlocal current_entry
            if current_entry:
                content.experience.append(current_entry)
                current_entry = None

        def _spill_buf(keep: int) -> List[str]:
            """Return the last ``keep`` header candidates; older buffered lines are
            body text of the previous entry."""
            texts = [b.text.strip() for b in header_buf]
            head, rest = texts[-keep:] if keep else [], texts[:-keep] if keep else texts
            if current_entry is not None:
                current_entry.work.extend(rest)
            header_buf.clear()
            return head

        def _add_body(entry: ExperienceEntry, text: str, is_bullet: bool) -> None:
            cleaned = text.lstrip(_BULLET_CHARS + " ").strip()
            if _TECH_LABEL_RE.match(cleaned) or (_DOT_TECH_RE.search(cleaned) and len(_DOT_TECH_RE.findall(cleaned)) >= 2
                                                and not is_bullet):
                entry.technologies.extend(_split_tech(cleaned))
            elif any(kw in cleaned.lower() for kw in ("achiev", "improv", "increas", "reduc", "deliver", "led ",
                                                       "built", "drove", "scaled", "launch", "design", "develop",
                                                       "creat")):
                entry.achievements.append(cleaned)
            else:
                entry.work.append(cleaned)

        # continuation lines of a wrapped section heading ("EXPERIENCE" /
        # "PROFESSIONNELLE") are not entry headers
        _exp_l1 = [sec for sec in sections if sec.name == "experience" and getattr(sec, "level", 1) == 1]
        _exp_heading_words = {w.lower() for sec in _exp_l1 for w in (sec.heading or "").split()}

        for ln in exp_lines:
            text = ln.text.strip()
            if not text:
                continue
            if not content.experience and current_entry is None and not header_buf and (
                    all(w.lower() in _exp_heading_words for w in text.split())
                    or any(_canonical_for(f"{sec.heading or ''} {text}") == "experience" for sec in _exp_l1)):
                continue
            is_bullet = text.startswith(_BULLETS)
            date_info = None if is_bullet else _extract_date(text)

            if date_info:
                start_iso, end_iso, is_present, raw_date = date_info
                pos = text.find(raw_date)
                before = text[:pos].strip(" |,;:\u2013\u2014-()")
                after = text[pos + len(raw_date):].strip(" |,;:\u2013\u2014-()")
                # header lines directly above (a short title / company line)
                buf_lines = [b for b in header_buf if _looks_like_header(b.text)]
                keep = min(2, len(buf_lines)) if (len(header_buf) <= 3 or buf_lines) else 0
                if current_entry is not None and awaiting:
                    keep = 0
                head = _spill_buf(keep) if keep else _spill_buf(0)
                _flush_exp()
                pieces = head + [p for p in (before, after) if p]
                role, org = _assign_role_org(pieces)
                current_entry = ExperienceEntry(org=org, role=role, start=start_iso, end=end_iso,
                                                is_present=is_present)
                awaiting = 2 if not (role and org) else 0
                continue

            if is_bullet:
                awaiting = 0
                if header_buf and current_entry is not None:
                    for b in header_buf:
                        current_entry.work.append(b.text.strip())
                    header_buf.clear()
                if current_entry is not None:
                    _add_body(current_entry, text, True)
                continue

            # non-bullet, no date
            if current_entry is not None and awaiting and _looks_like_header(text):
                role, org = _assign_role_org([text])
                if role and not current_entry.role:
                    current_entry.role = role
                    role = None
                if org and not current_entry.org:
                    current_entry.org = org
                elif not current_entry.org and role:
                    current_entry.org = role
                awaiting -= 1
                if current_entry.role and current_entry.org:
                    awaiting = 0
                continue
            awaiting = 0
            if _looks_like_header(text):
                header_buf.append(ln)
                if len(header_buf) > 3 and current_entry is not None:
                    current_entry.work.append(header_buf.pop(0).text.strip())
            elif current_entry is not None:
                _add_body(current_entry, text, False)
        if header_buf and current_entry is not None:
            current_entry.work.extend(b.text.strip() for b in header_buf)
        _flush_exp()

        # ADR-047: no dated entry at all (dates absent, or missed by OCR on a
        # scan): fall back to header lines - a short non-bullet line naming a
        # role (lexicon) or set as a heading / bold line - each with the
        # following short line, so the jobs are still listed (without dates).
        if not content.experience:
            i = 0
            n = len(exp_lines)
            while i < n:
                ln = exp_lines[i]
                t = ln.text.strip()
                header = (t and not t.startswith(_BULLETS) and _looks_like_header(t)
                          and (_role_score(t) > 0 or _is_entry_header(ln, _body_sz)))
                if not header:
                    i += 1
                    continue
                pieces = [t]
                nxt = exp_lines[i + 1].text.strip() if i + 1 < n else ""
                if nxt and not nxt.startswith(_BULLETS) and _looks_like_header(nxt) and _role_score(nxt) == 0:
                    pieces.append(nxt)
                    i += 1
                role, org = _assign_role_org(pieces)
                if role or org:
                    content.experience.append(ExperienceEntry(org=org, role=role))
                i += 1

    # ------------------------------------------------------------------
    # Projects (line-driven, capture ALL)
    # ------------------------------------------------------------------
    proj_lines = _sec_lines("projects")
    if proj_lines:
        current_proj: Optional[ProjectEntry] = None
        _LINK_RE = _re.compile(r'https?://|www\.|github\.com/', _re.IGNORECASE)
        _TAGLINE_RE = _re.compile(r'\s*[–—|]\s+(.+)$')

        def _flush_proj() -> None:
            nonlocal current_proj
            if current_proj:
                content.projects.append(current_proj)
                current_proj = None

        for ln in proj_lines:
            text = ln.text.strip()
            if not text:
                continue
            is_bullet = text.startswith(_BULLETS)
            is_tech_line = bool(_DOT_TECH_RE.search(text)) or bool(_re.search(
                r'\b(tech|stack|language|framework|tool)s?\b', text, _re.IGNORECASE
            ))
            is_link_line = bool(_LINK_RE.search(text))
            date_info = _extract_date(text)
            is_hdr = _is_entry_header(ln, _body_sz)

            if is_hdr or (not is_bullet and not is_tech_line and not date_info and
                          (current_proj is None or current_proj.work or current_proj.achievements)):
                # New project header
                _flush_proj()
                name_text = text
                # Extract tagline after separator
                m_tag = _TAGLINE_RE.search(name_text)
                tagline: Optional[str] = None
                if m_tag:
                    tagline = m_tag.group(1).strip()
                    name_text = name_text[:m_tag.start()].strip()
                current_proj = ProjectEntry(
                    name=name_text.rstrip("|•-").strip() or None,
                )
                if tagline and current_proj:
                    current_proj.work.insert(0, tagline)
            elif is_link_line and current_proj is not None:
                urls = URL_RE.findall(text)
                current_proj.links.extend(urls)
            elif date_info and not is_bullet:
                # Dated project header or date line
                start_iso, end_iso, is_present, raw_date = date_info
                before_date = text[:text.find(raw_date)].strip().rstrip("|,–—-").strip()
                if current_proj and not before_date:
                    # Date applies to current project
                    current_proj.start = start_iso
                    current_proj.end = end_iso
                    current_proj.is_present = is_present
                else:
                    _flush_proj()
                    current_proj = ProjectEntry(
                        name=before_date or None,
                        start=start_iso,
                        end=end_iso,
                        is_present=is_present,
                    )
            elif current_proj is not None:
                if is_tech_line:
                    current_proj.technologies.extend(_split_tech(text))
                elif is_bullet:
                    action_kws = ["achiev", "improv", "increas", "reduc",
                                  "deliver", "led", "built", "drove", "scaled"]
                    cleaned = text.lstrip(_BULLET_CHARS + " ").strip()
                    if any(kw in cleaned.lower() for kw in action_kws):
                        current_proj.achievements.append(cleaned)
                    else:
                        current_proj.work.append(cleaned)

        _flush_proj()

    # ------------------------------------------------------------------
    # Education (line-driven, bullet-split only on •/-)
    # ------------------------------------------------------------------
    edu_lines = _sec_lines("education")
    if edu_lines:
        current_edu: Optional[EducationEntry] = None
        _SCORE_RE = _re.compile(r'(CGPA|GPA|score|grade)[: ]*([\d.]+)', _re.IGNORECASE)

        def _flush_edu() -> None:
            nonlocal current_edu
            if current_edu:
                content.education.append(current_edu)
                current_edu = None

        def _edu_parts(raw_text: str, date_raw):
            # strip the date range / graduation year and split on strong separators
            t = raw_text.replace(date_raw, " ") if date_raw else raw_text
            t = _EDU_DATE_STRIP_RE.sub(" ", t)
            parts = [_strip_unbalanced(p.strip(" ,;:|-\u2013\u2014\u00b7")) for p in _EDU_SPLIT_RE.split(t)]
            return [p for p in parts if p and _re.search(r"[^\W\d_]", p)]

        def _edu_year(raw_text: str):
            ys = _EDU_YEAR_RE.findall(raw_text)
            return f"{ys[-1]}-01-01" if ys else None

        for ln in edu_lines:
            text = ln.text.strip()
            if not text:
                continue
            is_bullet = text.startswith(("•", "-", "–"))
            if is_bullet:
                # Only bullet markers split entries, not commas/colons
                text = text.lstrip("•-– ").strip()
                _flush_edu()
                current_edu = None

            date_info = _extract_date(text)
            score_m = _SCORE_RE.search(text)
            parts = _edu_parts(text, date_info[3] if date_info else None)
            inst_p = next((p for p in parts if _EDU_INST_RE.search(p)), None)
            deg_p = next((p for p in parts if p is not inst_p and _EDU_DEGREE_RE.search(p)), None)

            # A new entry starts on an entry header, on the first line, or when the
            # current entry already has both parts and this line names a new
            # institution / degree (ADR-046: degree-first layouts were stored with
            # the degree as institution and the institution dropped).
            new_entry = _is_entry_header(ln, _body_sz) or current_edu is None
            if (not new_entry and current_edu.degree and current_edu.institution
                    and (inst_p or deg_p) and not date_info and not score_m):
                new_entry = True

            if new_entry:
                _flush_edu()
                rest = [p for p in parts if p is not inst_p and p is not deg_p]
                if inst_p or deg_p:
                    institution = inst_p or (rest[0] if rest else "")
                    degree = deg_p
                elif len(parts) >= 2:
                    institution, degree = parts[0], parts[1]
                else:
                    institution = parts[0] if parts else text
                    degree = None
                start_iso = end_iso = None
                if date_info:
                    start_iso, end_iso, _, _ = date_info
                else:
                    end_iso = _edu_year(text)
                current_edu = EducationEntry(
                    institution=institution or "",
                    degree=degree,
                    start=start_iso,
                    end=end_iso,
                    score=score_m.group(2) if score_m else None,
                )
            elif current_edu is not None:
                if date_info and not current_edu.start:
                    start_iso, end_iso, _, _ = date_info
                    current_edu.start = start_iso
                    current_edu.end = end_iso
                elif not date_info and not current_edu.end and _edu_year(text):
                    current_edu.end = _edu_year(text)
                if score_m and not current_edu.score:
                    current_edu.score = score_m.group(2)
                cur_inst_is_degree = bool(current_edu.institution) and bool(
                    _EDU_DEGREE_RE.search(current_edu.institution)) and not _EDU_INST_RE.search(current_edu.institution)
                if inst_p and (not current_edu.institution or cur_inst_is_degree):
                    if cur_inst_is_degree and not current_edu.degree:
                        current_edu.degree = current_edu.institution
                    current_edu.institution = inst_p
                    if deg_p and not current_edu.degree:
                        current_edu.degree = deg_p
                elif not current_edu.degree and parts and not score_m:
                    cand = deg_p or parts[0]
                    if cand != current_edu.institution:
                        current_edu.degree = cand
                elif not current_edu.institution and parts:
                    current_edu.institution = inst_p or parts[0]
        _flush_edu()

    # ------------------------------------------------------------------
    # Certifications (line-driven, bullet-split only)
    # ------------------------------------------------------------------
    cert_lines = _sec_lines("certifications")
    if cert_lines:
        current_cert: Optional[CertificationEntry] = None
        _CRED_RE = _re.compile(
            r'(credential|certificate|cert)\s*(id|#|no\.?)[: ]*([A-Za-z0-9_-]+)',
            _re.IGNORECASE,
        )
        _CERT_DATE_RE = _re.compile(
            r'\b([A-Za-z]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})\b'
        )

        def _flush_cert() -> None:
            nonlocal current_cert
            if current_cert:
                content.certifications.append(current_cert)
                current_cert = None

        for ln in cert_lines:
            text = ln.text.strip()
            if not text:
                continue
            # Split only on bullet markers, not commas/colons
            is_bullet = text.startswith(("•", "-", "–"))
            if is_bullet:
                _flush_cert()
                text = text.lstrip("•-– ").strip()

            cred_m = _CRED_RE.search(text)
            date_m = _CERT_DATE_RE.search(text)
            cert_dt = _parse_date_cached(date_m.group(1)) if date_m else None

            # Pipe-separated: name | issuer
            parts_pipe = [p.strip() for p in text.split("|")]
            if len(parts_pipe) >= 2:
                name = parts_pipe[0]
                issuer = parts_pipe[1]
            else:
                name = text
                issuer = None

            if _is_entry_header(ln, _body_sz) or current_cert is None or is_bullet:
                _flush_cert()
                current_cert = CertificationEntry(
                    name=name,
                    issuer=issuer,
                    date=cert_dt.isoformat() if cert_dt else None,
                    credential_id=cred_m.group(3) if cred_m else None,
                )
            else:
                # Additional detail for current cert
                if not current_cert.issuer and issuer:
                    current_cert.issuer = issuer
                if not current_cert.date and cert_dt:
                    current_cert.date = cert_dt.isoformat()
                if not current_cert.credential_id and cred_m:
                    current_cert.credential_id = cred_m.group(3)
                if not current_cert.url and URL_RE.search(text):
                    current_cert.url = URL_RE.search(text).group(0)

        _flush_cert()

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



# ---------------------------------------------------------------------------
# ADR-040: typed-entry attestation (per-field provenance, completeness,
# multi-page spans, versioned confidence, word-level traceability)
# ---------------------------------------------------------------------------
CONFIDENCE_MODEL = "v1"

# Required fields per entry type -> completeness COMPLETE | PARTIAL
REQUIRED_FIELDS: Dict[str, Tuple[str, ...]] = {
    "experience": ("org", "role", "start"),
    "projects": ("name",),
    "education": ("institution", "degree"),
    "certifications": ("name",),
}
# Scalar text fields traced per entry type (lists are traced item by item)
_TEXT_FIELDS: Dict[str, Tuple[str, ...]] = {
    "experience": ("org", "role"),
    "projects": ("name", "role"),
    "education": ("institution", "degree", "field", "score"),
    "certifications": ("name", "issuer", "credential_id", "url"),
}
_LIST_FIELDS: Dict[str, Tuple[str, ...]] = {
    "experience": ("technologies", "work", "achievements"),
    "projects": ("technologies", "work", "achievements", "links"),
}
_DATE_FIELDS: Dict[str, Tuple[str, ...]] = {
    "experience": ("start", "end"),
    "projects": ("start", "end"),
    "education": ("start", "end"),
    "certifications": ("date",),
}


def _round_bbox(b) -> List[float]:
    return [round(float(v), 1) for v in b]


def spans_for(word_ids: List[str], by_id: Dict[str, object]) -> List[Dict]:
    """One {page, bbox} per page (bbox = rounded union of that page's words).
    A union bbox never crosses pages."""
    pages: Dict[int, List[float]] = {}
    order: List[int] = []
    for wid in word_ids:
        w = by_id.get(wid)
        if w is None or len(getattr(w, "bbox", []) or []) < 4:
            continue
        pg = int(getattr(w, "page", 1) or 0)
        b = list(w.bbox)
        if pg not in pages:
            pages[pg] = list(b)
            order.append(pg)
        else:
            u = pages[pg]
            pages[pg] = [min(u[0], b[0]), min(u[1], b[1]), max(u[2], b[2]), max(u[3], b[3])]
    return [{"page": pg, "bbox": _round_bbox(pages[pg])} for pg in order]


class _SectionTracer:
    """Maps strings back to exact words of ONE section (ADR-037 exact-word rule)."""

    def __init__(self, words, line_of: Dict[str, int]):
        self.words = [w for w in words if WordIndex._key(w.text)]
        self.keys = [WordIndex._key(w.text) for w in self.words]
        self.line_of = line_of
        self.used: Set[str] = set()

    def trace(self, text: str) -> Tuple[List[str], bool]:
        """(word_ids, verbatim): verbatim = contiguous exact match on ONE line."""
        parts = [WordIndex._key(p) for p in str(text or "").split()]
        parts = [p for p in parts if p]
        if not parts:
            return [], False
        n = len(parts)
        best = None
        for i in range(0, len(self.keys) - n + 1):
            if self.keys[i:i + n] != parts:
                continue
            ids = [w.word_id for w in self.words[i:i + n]]
            fresh = not any(x in self.used for x in ids)
            if best is None or (fresh and not best[1]):
                best = (ids, fresh)
                if fresh:
                    break
        if best is not None:
            ids = best[0]
            self.used.update(ids)
            one_line = len({self.line_of.get(x) for x in ids}) == 1
            return ids, one_line
        # scattered: each part's first exact occurrence, in order
        ids: List[str] = []
        pos = 0
        for part in parts:
            hit = None
            for j in range(pos, len(self.keys)):
                if self.keys[j] == part:
                    hit = j
                    break
            if hit is None:
                return [], False
            ids.append(self.words[hit].word_id)
            pos = hit + 1
        self.used.update(ids)
        return ids, False


def _months_between(a: date, b: date) -> int:
    return max(0, (b.year - a.year) * 12 + (b.month - a.month))


def entry_confidence(required_ratio: float, stated_ratio: float, traced_ratio: float) -> float:
    """Confidence model v1 (ADR-040): deterministic heuristic score in [0,1],
    NOT a probability: 0.5*required + 0.3*stated + 0.2*traced, 2 decimals."""
    c = 0.5 * required_ratio + 0.3 * stated_ratio + 0.2 * traced_ratio
    return round(min(1.0, max(0.0, c)), 2)


def _attest_content_tree(tree: Dict, sections, lines, word_records, date_intervals,
                         as_of_date: Optional[date], track: str) -> Dict:
    """Add provenance / completeness / spans / confidence / word_ids to the
    content tree (resume track only; job_description trees are unchanged)."""
    if not tree or track != "resume":
        return tree
    by_id = {w.word_id: w for w in word_records}
    line_of: Dict[str, int] = {}
    for li, ln in enumerate(lines):
        for wid in ln.word_ids:
            line_of[wid] = li

    def _section_words(name: str):
        ids: List[str] = []
        for sec in sections:
            if sec.name != name:
                continue
            if lines:
                for li in range(sec.start_line, min(sec.end_line, len(lines) - 1) + 1):
                    ids.extend(lines[li].word_ids)
            else:
                ids.extend(sec.word_ids)
        return [by_id[i] for i in ids if i in by_id]

    tracers: Dict[str, _SectionTracer] = {}

    def _tracer(name: str) -> _SectionTracer:
        if name not in tracers:
            tracers[name] = _SectionTracer(_section_words(name), line_of)
        return tracers[name]

    def _uniq(ids: List[str]) -> List[str]:
        seen: Set[str] = set()
        return [i for i in ids if not (i in seen or seen.add(i))]

    # -------- typed entries --------
    for etype in ("experience", "projects", "education", "certifications"):
        tr = _tracer(etype)
        sec_ids = {w.word_id for w in tr.words}
        for entry in tree.get(etype) or []:
            fprov: Dict[str, str] = {}
            frefs: Dict[str, List[str]] = {}
            all_ids: List[str] = []
            text_fields = 0
            traced_fields = 0
            for f in _TEXT_FIELDS.get(etype, ()):
                val = entry.get(f)
                if not val:
                    continue
                text_fields += 1
                ids, verbatim = tr.trace(val)
                if ids:
                    traced_fields += 1
                frefs[f] = ids
                all_ids += ids
                stated = bool(ids) and verbatim
                if f == "role" and stated:
                    # role is a heuristic split unless it is its own line
                    li = line_of.get(ids[0])
                    stated = li is not None and len(lines[li].word_ids) == len(ids)
                fprov[f] = "STATED" if stated else "DERIVED"
            for f in _LIST_FIELDS.get(etype, ()):
                items = entry.get(f) or []
                if not items:
                    continue
                ids_f: List[str] = []
                ok = True
                for item in items:
                    text_fields += 1
                    ids, verbatim = tr.trace(item)
                    if ids:
                        traced_fields += 1
                    ok = ok and bool(ids) and verbatim
                    ids_f += ids
                frefs[f] = ids_f
                all_ids += ids_f
                fprov[f] = "STATED" if ok else "DERIVED"
            # dates: STATED when the matching interval sits on the entry's
            # header line, DERIVED when bound from another line / not found
            date_ids: List[str] = []
            for f in _DATE_FIELDS.get(etype, ()):
                if not entry.get(f) and not (f == "end" and entry.get("is_present")):
                    continue
                hit = None
                for di in date_intervals:
                    if di.word_ids and set(di.word_ids) <= sec_ids and (
                        di.start == entry.get(f) or (f == "end" and di.end == entry.get(f))
                        or (f == "end" and entry.get("is_present") and di.is_present
                            and di.start == entry.get("start"))
                    ):
                        hit = di
                        break
                head_lines = {line_of.get(i) for i in (frefs.get("org") or frefs.get("name")
                                                       or frefs.get("institution") or [])}
                if hit is not None:
                    date_ids += list(hit.word_ids)
                    same = bool(head_lines) and line_of.get(hit.word_ids[0]) in head_lines
                    fprov[f] = "STATED" if same else "DERIVED"
                else:
                    fprov[f] = "DERIVED"
            if date_ids:
                frefs["dates"] = _uniq(date_ids)
                all_ids += date_ids
            # duration (experience/projects): DERIVED from start..end|as_of
            if etype in ("experience", "projects"):
                s_d = _parse_iso(entry.get("start"))
                e_d = as_of_date if entry.get("is_present") else _parse_iso(entry.get("end"))
                if s_d and e_d and e_d >= s_d:
                    m = _months_between(s_d, e_d)
                    entry["duration_months"] = m
                    entry["duration"] = f"{m // 12}y {m % 12}m"
                    fprov["duration"] = "DERIVED"
                else:
                    entry["duration_months"] = None
            req = REQUIRED_FIELDS.get(etype, ())
            present = [f for f in req if entry.get(f)]
            completeness = "COMPLETE" if len(present) == len(req) else "PARTIAL"
            key = [f for f in fprov if f != "duration"]
            stated_ratio = (sum(1 for f in key if fprov[f] == "STATED") / len(key)) if key else 0.0
            ids = _uniq(all_ids)
            sp = spans_for(ids, by_id)
            entry["word_ids"] = ids
            entry["spans"] = sp
            entry["page"] = sp[0]["page"] if sp else None
            entry["field_refs"] = frefs
            entry["field_provenance"] = fprov
            entry["provenance"] = "DERIVED" if any(fprov.get(f) == "DERIVED" for f in key) else "STATED"
            entry["completeness"] = completeness
            entry["confidence"] = entry_confidence(
                len(present) / len(req) if req else 1.0,
                stated_ratio,
                (traced_fields / text_fields) if text_fields else 0.0,
            )

    # -------- personal (contact section) --------
    personal = tree.get("personal") or {}
    if personal:
        tr = _tracer("contact")
        whole = _SectionTracer([w for w in word_records if w.word_id in line_of], line_of)
        refs: Dict[str, Dict] = {}
        for f in ("name", "title", "email", "phone", "location"):
            val = personal.get(f)
            if not val:
                continue
            ids, verbatim = tr.trace(val)
            if not ids and f == "name":
                ids, verbatim = whole.trace(val)
            refs[f] = {"word_ids": ids, "spans": spans_for(ids, by_id),
                       "provenance": "STATED" if ids and verbatim else "DERIVED"}
        link_refs = []
        for link in personal.get("links") or []:
            ids, verbatim = tr.trace(link)
            link_refs.append({"text": link, "word_ids": ids, "spans": spans_for(ids, by_id),
                              "provenance": "STATED" if ids and verbatim else "DERIVED"})
        personal["field_refs"] = refs
        personal["link_refs"] = link_refs

    # -------- skills (skills section) --------
    tr = _tracer("skills")
    for cat in tree.get("skills") or []:
        cat_refs = []
        for item in cat.get("items") or []:
            ids, verbatim = tr.trace(item)
            cat_refs.append({"text": item, "word_ids": ids, "spans": spans_for(ids, by_id),
                             "provenance": "STATED" if ids and verbatim else "DERIVED"})
        cat["item_refs"] = cat_refs

    tree["confidence_model"] = CONFIDENCE_MODEL
    return tree


def extract_structure(clean_text: str, word_records, track: str = "resume", uploaded_at: Optional[float] = None, flag_records=None, as_of=None, page_sizes=None) -> StructureResult:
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
    # as_of (ADR-040): explicit ISO date (sealed in Phase1Output.as_of) wins;
    # else derived from uploaded_at. Never date.today().
    as_of_date: Optional[date] = _parse_iso(as_of) if as_of else None
    if as_of_date is None and uploaded_at:
        as_of_date = as_of_from_uploaded_at(uploaded_at)

    # ------------------------------------------------------------------
    # Line building + section detection
    # ------------------------------------------------------------------
    lines: List[Line] = []
    body_median_size: Optional[float] = None
    line_pitch: float = 12.0
    blocks_out = None
    name_band_text = None

    if config.structure_layout_enabled and word_records:
        lines, body_median_size, line_pitch = _build_lines(word_records, config)
        lines = _classify_lines(lines, body_median_size, config)
        if getattr(config, "structure_segmentation", "lines") == "blocks":
            sections, seg_rule_flags, blocks_out, name_band_text = _segment_sections_blocks(
                lines, config, line_pitch, word_records,
            )
        else:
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

    seen_emails = set()
    for m in EMAIL_RE.finditer(clean_text):
        v = clean_email(m.group(0)).lower()
        seen_emails.add(v)
        add_field("email", v, m.group(0))
    # ADR-047: OCR misreads inside addresses: a doubled "@@" or a comma before the
    # domain ending ("jane@mail,com")
    for m in OCR_EMAIL_RE.finditer(clean_text):
        v = clean_email(re.sub(r"@+", "@", m.group(0)).replace(",", ".")).lower()
        if v not in seen_emails and EMAIL_RE.fullmatch(v):
            seen_emails.add(v)
            add_field("email", v, m.group(0))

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
        start_parsed, end_parsed = _parse_range_pair(start_raw, None if _is_present(end_raw) else end_raw)
        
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
    # ADR-046: one find() per interval (was one per interval per "present",
    # plus a re-sort: super-quadratic, a 51 KB text took > 40 s)
    import bisect
    iv_pos = []
    for idx, di in enumerate(date_intervals):
        pos = clean_text.find(di.raw_text) if di.raw_text else -1
        if pos != -1:
            iv_pos.append((pos + len(di.raw_text), pos, idx))
    iv_pos.sort()
    ends = [e for e, _, _ in iv_pos]
    if as_of_date and iv_pos:
        for m in present_pattern.finditer(clean_text):
            k = bisect.bisect_right(ends, m.start())
            if k == 0:
                continue
            # most recent interval that ends before this "Present" (by start position)
            _, _, idx = max(iv_pos[:k], key=lambda t: t[1]) if k < 64 else max(iv_pos[k - 64:k], key=lambda t: t[1])
            di = date_intervals[idx]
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

        # F4: Text outside margins - real page width per page (ADR-041 A6;
        # page_sizes {page: (w, h)}, default US Letter) and config margin
        margin = float(getattr(config, "structure_margin_pt", 40.0))
        for line in lines:
            if line.bbox and len(line.bbox) >= 4:
                pw = float((page_sizes or {}).get(line.page, (612.0, 792.0))[0])
                if line.bbox[0] < margin or line.bbox[2] > pw - margin:
                    rule_flags.append(RULE_F4)
                    break

        # F5: Unusual character spacing (bbox width vs text length), config limit
        max_ppc = float(getattr(config, "structure_max_pt_per_char", 15.0))
        for line in lines:
            if line.bbox and len(line.bbox) >= 4 and line.text.strip():
                width = line.bbox[2] - line.bbox[0]
                char_count = len(line.text.strip())
                if char_count > 0 and width / char_count > max_ppc:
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
    tree_raw = dataclasses.asdict(content_tree) if content_tree else None
    if tree_raw is not None and name_band_text:
        tree_raw["personal"]["name"] = name_band_text  # ADR-043 C4: the name band, never a section
    content_tree_dict = _attest_content_tree(
        tree_raw, sections, lines, word_records, date_intervals, as_of_date, track,
    ) if tree_raw is not None else None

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
        "content_tree": content_tree_dict,
    }
    if blocks_out is not None:  # ADR-043: structural Block records (only when produced)
        record_payload["blocks"] = blocks_out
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
        content_tree=content_tree_dict,
        blocks=blocks_out,
        name_band=name_band_text,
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
