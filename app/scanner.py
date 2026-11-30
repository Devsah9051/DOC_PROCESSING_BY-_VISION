from __future__ import annotations

import hashlib
import io
import os
import zipfile
from dataclasses import dataclass, field
from typing import Optional

import pymupdf
import pikepdf
import yara
from defusedxml import ElementTree as DefusedET

from app.config import config

# --- YARA rules with refined severity classification ---
# High severity = always quarantine (never strip)
# Medium severity = safe to strip with targeted sanitization

YARA_RULES = """
rule eicar_test {
    meta:
        description = "Detects EICAR test file signature"
        severity = "High"
    strings:
        $eicar = "EICAR-STANDARD-ANTIVIRUS-TEST-FILE"
    condition:
        $eicar
}

rule pdf_javascript_high {
    meta:
        description = "Detects embedded JavaScript in PDF (High - quarantine)"
        severity = "High"
    strings:
        $js = /\\/JS[\\s\\/<>\\[\\]()%]/
        $javascript = /\\/JavaScript[\\s\\/<>\\[\\]()%]/
    condition:
        any of them
}

rule pdf_openaction_informational {
    meta:
        description = "Detects PDF OpenAction (Informational - scan only)"
        severity = "Informational"
    strings:
        $openaction = /\\/OpenAction\\s*/
    condition:
        $openaction
}

rule pdf_launch_high {
    meta:
        description = "Detects PDF Launch action (High - quarantine)"
        severity = "High"
    strings:
        $launch = /\\/Launch[\\s\\/<>\\[\\]()%]/
    condition:
        $launch
}

rule pdf_richmedia_high {
    meta:
        description = "Detects RichMedia in PDF (High - quarantine)"
        severity = "High"
    strings:
        $richmedia = /\\/RichMedia[\\s\\/<>\\[\\]()%]/
    condition:
        $richmedia
}

rule pdf_embeddedfile_high {
    meta:
        description = "Detects EmbeddedFiles in PDF (High - quarantine)"
        severity = "High"
    strings:
        $embeddedfiles = /\\/EmbeddedFiles[\\s\\/<>\\[\\]()%]/
    condition:
        $embeddedfiles
}

rule pdf_xfa_high {
    meta:
        description = "Detects XFA forms in PDF (High - quarantine)"
        severity = "High"
    strings:
        $xfa = /\\/XFA[\\s\\/<>\\[\\]()%]/
    condition:
        $xfa
}

rule pdf_aa_high {
    meta:
        description = "Detects PDF AA (Additional Actions) (High - quarantine)"
        severity = "High"
    strings:
        $aa = /\\/AA[\\s\\/<>\\[\\]()%]/
    condition:
        $aa
}

rule pdf_annotations_medium {
    meta:
        description = "Detects PDF Annotations (Informational - scan only)"
        severity = "Informational"
    strings:
        $annot = /\\/Annot\\s*/
        $widget = /\\/Widget\\s*/
        $film = /\\/Film\\s*/
        $sound = /\\/Sound\\s*/
    condition:
        any of them
}

rule pdf_metadata_medium {
    meta:
        description = "Detects PDF Metadata/XMP (Informational - scan only)"
        severity = "Informational"
    strings:
        $metadata = /\\/Metadata\\s*/
    condition:
        $metadata
}

rule pdf_acroform_medium {
    meta:
        description = "Detects PDF AcroForm (Informational - scan only)"
        severity = "Informational"
    strings:
        $acroform = /\\/AcroForm\\s*/
    condition:
        $acroform
}

rule vba_macro_high {
    meta:
        description = "Detects VBA macros in DOCX (High - quarantine)"
        severity = "High"
    strings:
        $vbaproj = "vbaProject.bin" nocase
        $vbadata = "vbaData.xml" nocase
    condition:
        (uint32(0) == 0x04034b50 or uint32(0) == 0xe011cfd0) and any of them
}

rule dde_auto_high {
    meta:
        description = "Detects DDEAUTO in DOCX (High - quarantine)"
        severity = "High"
    strings:
        $dde = "DDEAUTO" nocase
    condition:
        (uint32(0) == 0x04034b50 or uint32(0) == 0xe011cfd0) and $dde
}

rule external_link_medium {
    meta:
        description = "Detects external HTTP/HTTPS links (Informational - scan only)"
        severity = "Informational"
    strings:
        $http = "http://"
        $https = "https://"
        $file = "file://"
    condition:
        any of them
}

rule zip_path_traversal_high {
    meta:
        description = "Detects path traversal in ZIP entries (High - quarantine)"
        severity = "High"
    strings:
        // ".." path segment inside a ZIP local-file-header (30-byte header) or
        // central-directory (46-byte header) file name - never matches PDF/TXT.
        $lfh = /PK\\x03\\x04.{26}[^\\x00]{0,255}\\.\\.[\\x2f\\x5c]/s
        $cdh = /PK\\x01\\x02.{42}[^\\x00]{0,255}\\.\\.[\\x2f\\x5c]/s
    condition:
        uint32(0) == 0x04034b50 and any of them
}

rule docx_custom_props_medium {
    meta:
        description = "Detects DOCX custom properties (Informational - scan only)"
        severity = "Informational"
    strings:
        $custom = "docProps/custom.xml"
    condition:
        $custom
}
"""

_yara_rules: Optional[yara.Rules] = None


def _get_yara_rules() -> yara.Rules:
    global _yara_rules
    if _yara_rules is None:
        _yara_rules = yara.compile(source=YARA_RULES)
    return _yara_rules


# --- Scan findings ---

@dataclass
class ScanFinding:
    """A single threat finding from any scanner stage."""
    rule_id: str
    stage: str  # "magic", "zip", "yara", "cdr", "structural", "encryption"
    scan_layer: str  # "raw"|"yara"|"structural"|"cdr"|"encryption"|"zip"
    severity: str  # "High", "Medium", "Low", "Informational"
    description: str
    matched_strings: list[str] = field(default_factory=list)


@dataclass
class SanitizedArtifact:
    """Output of the CDR pipeline — safe for OCR/LLM consumption."""
    sha256: str
    raw_sha256: str  # SHA-256 of original upload (immutable, for audit)
    file_type: str  # "pdf", "docx", "text"
    original_size: int
    sanitized_size: int
    sanitized_bytes: bytes
    scan_engine: str
    infected: bool
    threat_name: Optional[str] = None
    findings: list[ScanFinding] = field(default_factory=list)
    cdr_applied: bool = False
    cdr_method: Optional[str] = None
    sanitized_artifact_uri: Optional[str] = None  # derived artifact storage URI
    scanned_at: float = 0.0


# --- Step 1: Magic-Byte Check ---

PDF_HEADER = b"%PDF-"
DOCX_HEADER = b"PK\x03\x04"


def magic_byte_check(file_bytes: bytes) -> tuple[str, Optional[ScanFinding], Optional[str]]:
    """Validate file type from magic bytes and detect encryption.

    Returns (file_type, finding_if_rejected, encryption_reason_if_any).
    """
    # Detect password-protected PDF before YARA can't see inside
    if file_bytes.startswith(PDF_HEADER):
        # Quick check for /Encrypt in trailer (first 2KB usually enough for small PDFs)
        # Full detection done in encryption_check step
        return "pdf", None, None

    if file_bytes.startswith(DOCX_HEADER):
        return "docx", None, None

    # Try plain text
    try:
        file_bytes.decode("utf-8")
        return "text", None, None
    except UnicodeDecodeError:
        finding = ScanFinding(
            rule_id="INVALID_FILE_TYPE",
            stage="magic",
            scan_layer="magic",
            severity="High",
            description="File does not match PDF, DOCX, or valid UTF-8 text",
        )
        return "unknown", finding, None


def encryption_check(file_bytes: bytes, file_type: str) -> Optional[ScanFinding]:
    """Detect password-protected/encrypted files.

    Returns finding if encrypted, None if safe.
    Only flags explicit PasswordError — other pikepdf errors are passed
    to structural_parse_check for handling.
    """
    if file_type == "pdf":
        try:
            with pikepdf.open(io.BytesIO(file_bytes)) as pdf:
                if pdf.is_encrypted:
                    return ScanFinding(
                        rule_id="PDF_ENCRYPTED",
                        stage="encryption",
                        scan_layer="encryption",
                        severity="High",
                        description="PDF is password-protected / encrypted",
                    )
        except pikepdf.PasswordError:
            return ScanFinding(
                rule_id="PDF_PASSWORD_PROTECTED",
                stage="encryption",
                scan_layer="encryption",
                severity="High",
                description="PDF is password-protected",
            )
        except Exception:
            return None
    elif file_type == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                for entry in zf.infolist():
                    if entry.flag_bits & 0x1:  # encrypted flag (bit 0)
                        return ScanFinding(
                            rule_id="DOCX_ENCRYPTED",
                            stage="encryption",
                            scan_layer="encryption",
                            severity="High",
                            description="DOCX is password-protected / encrypted",
                        )
        except zipfile.BadZipFile:
            return None  # handled by zip_bomb_guard
    return None


# --- Step 2: Zip-Bomb Guard ---

def zip_bomb_guard(file_bytes: bytes, file_type: str, cfg) -> Optional[ScanFinding]:
    """Check DOCX (ZIP) for archive bombs and path traversal."""
    if file_type != "docx":
        return None

    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            entries = zf.infolist()

            if len(entries) > cfg.max_zip_entries:
                return ScanFinding(
                    rule_id="ZIP_ENTRY_COUNT",
                    stage="zip",
                    scan_layer="zip",
                    severity="High",
                    description=f"Too many ZIP entries: {len(entries)} > {cfg.max_zip_entries}",
                )

            bomb = zip_bomb_reason(entries, cfg.max_compression_ratio)
            if bomb:
                return ScanFinding(
                    rule_id="ZIP_BOMB_RATIO",
                    stage="zip",
                    scan_layer="zip",
                    severity="High",
                    description=bomb,
                )

            for entry in entries:
                if ".." in entry.filename or entry.filename.startswith("/"):
                    return ScanFinding(
                        rule_id="ZIP_PATH_TRAVERSAL",
                        stage="zip",
                        scan_layer="zip",
                        severity="High",
                        description=f"Path traversal in ZIP entry: {entry.filename}",
                    )
    except zipfile.BadZipFile:
        return ScanFinding(
            rule_id="BAD_ZIP",
            stage="zip",
            scan_layer="zip",
            severity="High",
            description="DOCX file is not a valid ZIP archive",
        )

    return None


MAX_UNCOMPRESSED_TOTAL = 100 * 1024 * 1024   # whole package
MAX_UNCOMPRESSED_ENTRY = 50 * 1024 * 1024    # one part
ENTRY_RATIO_MIN_SIZE = 1024 * 1024           # per-entry ratio only for parts > 1 MB


def zip_bomb_reason(entries, max_ratio: float):
    """ADR-046: the aggregate ratio alone let ~9 MB of STORED noise hide one part
    that deflates to ~900 MB (aggregate ratio ~91 < 100). Check per-entry ratio
    and absolute sizes too. Returns a description or None."""
    total_c = sum(i.compress_size for i in entries)
    total_u = sum(i.file_size for i in entries)
    if total_c > 0 and total_u / total_c > max_ratio:
        return f"Compression ratio {total_u / total_c:.1f}x > {max_ratio}x"
    if total_u > MAX_UNCOMPRESSED_TOTAL:
        return f"Uncompressed size {total_u} > {MAX_UNCOMPRESSED_TOTAL}"
    for i in entries:
        if i.file_size > MAX_UNCOMPRESSED_ENTRY:
            return f"Entry {i.filename!r} uncompresses to {i.file_size} > {MAX_UNCOMPRESSED_ENTRY}"
        if i.file_size > ENTRY_RATIO_MIN_SIZE and i.compress_size > 0 and i.file_size / i.compress_size > max_ratio:
            return f"Entry {i.filename!r} ratio {i.file_size / i.compress_size:.1f}x > {max_ratio}x"
    return None


# --- Step 3b: Injection pattern scan for DOCX metadata and link targets ---



def _scan_docx_for_injection(file_bytes: bytes) -> list[ScanFinding]:
    """Injection scan of every DOCX story / metadata part (ADR-046: shared,
    normalised patterns from app.injection; footers, footnotes, comments and
    custom properties included; runs joined so split phrases match)."""
    from app.injection import scan_docx_parts
    findings: list[ScanFinding] = []
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            for part_name, strong, weak in scan_docx_parts(zf):
                findings.append(ScanFinding(
                    rule_id="DOCX_INJECTION_PATTERN" if strong else "DOCX_INJECTION_WEAK",
                    stage="injection",
                    scan_layer="docx_metadata",
                    severity="High" if strong else "Low",
                    description=f"Injection pattern detected in {part_name}",
                    matched_strings=list(weak)[:3],
                ))
    except zipfile.BadZipFile:
        pass
    return findings

# PDF action rules (ADR-039 P0-2): a raw-byte hit is only a signal; the key
# must be confirmed in a decompressed object dictionary (or the trailer).
PDF_ACTION_RULES: dict[str, tuple[str, ...]] = {
    "pdf_javascript_high": ("JS", "JavaScript"),
    "pdf_launch_high": ("Launch",),
    "pdf_richmedia_high": ("RichMedia",),
    "pdf_embeddedfile_high": ("EmbeddedFiles",),
    "pdf_xfa_high": ("XFA",),
    "pdf_aa_high": ("AA",),
}
# PDF name followed by a PDF delimiter (so /AAAAAA+Font or /JSmith never match)
_PDF_KEY_RE = None


def _pdf_key_re():
    global _PDF_KEY_RE
    if _PDF_KEY_RE is None:
        import re
        names = sorted({n for ns in PDF_ACTION_RULES.values() for n in ns}, key=len, reverse=True)
        _PDF_KEY_RE = re.compile(r"/(" + "|".join(names) + r")(?=[\s/<>\[\]()%]|$)")
    return _PDF_KEY_RE


# ADR-046: action TYPES that reach outside the document (remote file / UNC leak,
# form submission, data import, media) and link URI schemes other than web/mail/tel.
DANGEROUS_ACTION_TYPES = ("GoToR", "GoToE", "SubmitForm", "ImportData", "Launch", "Rendition", "Sound",
                          "Movie", "JavaScript")
SAFE_URI_SCHEMES = ("http", "https", "mailto", "tel")


def pdf_dangerous_actions(file_bytes: bytes) -> "list[str]":
    """Descriptions of dangerous actions / URIs found in object dictionaries."""
    import re
    out: list[str] = []
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return out
    try:
        s_rx = re.compile(r"/S\s*/(" + "|".join(DANGEROUS_ACTION_TYPES) + r")(?=[\s/<>\[\]()%]|$)")
        uri_rx = re.compile(r"/URI\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)")
        for xref in range(1, min(doc.xref_length(), 200_000)):
            try:
                src = doc.xref_object(xref, compressed=False) or ""
            except Exception:
                continue
            for m in s_rx.finditer(src):
                out.append(f"/S /{m.group(1)} action (xref {xref})")
            for m in uri_rx.finditer(src):
                raw = m.group(1)
                if raw.startswith("<"):
                    try:
                        val = bytes.fromhex(re.sub(r"\s", "", raw[1:-1])).decode("latin-1")
                    except Exception:
                        val = ""
                else:
                    val = raw[1:-1].replace("\\(", "(").replace("\\)", ")")
                val = val.strip().lstrip("\ufeff")
                sm = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):", val)
                if val.startswith("\\\\") or (sm and sm.group(1).lower() not in SAFE_URI_SCHEMES):
                    out.append(f"URI scheme {(sm.group(1) if sm else 'UNC')!r} (xref {xref})")
            if len(out) >= 20:
                break
    finally:
        doc.close()
    return out


def pdf_action_keys(file_bytes: bytes, doc=None) -> "set[str] | None":
    """Return the PDF action keys present in decompressed object dictionaries.

    Returns None when the PDF cannot be parsed into objects: confirmation is
    then impossible and callers must fail closed (keep raw hits High).

    Uses pymupdf ``xref_object(x, compressed=False)`` for every xref (this also
    resolves objects stored inside compressed object streams) plus the trailer.
    Stream *contents* are not inspected, so random bytes inside compressed
    content/font streams can never produce a key.
    """
    keys: set[str] = set()
    own = False
    try:
        if doc is None:
            doc = pymupdf.open(stream=file_bytes, filetype="pdf")
            own = True
        rx = _pdf_key_re()
        sources = []
        try:
            sources.append(doc.pdf_trailer() or "")
        except Exception:
            pass
        for xref in range(1, doc.xref_length()):
            try:
                sources.append(doc.xref_object(xref, compressed=False) or "")
            except Exception:
                continue
        for src in sources:
            for m in rx.finditer(src):
                keys.add(m.group(1))
    except Exception:
        return None
    finally:
        if own and doc is not None:
            try:
                doc.close()
            except Exception:
                pass
    return keys


def _docx_dde_fields(file_bytes: bytes) -> bool:
    """True when a decompressed DOCX XML part carries a DDE / DDEAUTO field."""
    import re
    rx = re.compile(r"\bDDE(AUTO)?\b", re.IGNORECASE)
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            for name in zf.namelist():
                if not name.endswith(".xml") or not name.startswith("word/"):
                    continue
                try:
                    text = zf.read(name).decode("utf-8", errors="replace")
                except Exception:
                    continue
                for instr in re.findall(r"<w:instrText[^>]*>([^<]*)</w:instrText>|w:instr=\"([^\"]*)\"", text):
                    if any(rx.search(part or "") for part in instr):
                        return True
    except Exception:
        return False
    return False


_DOCX_ACTIVE_REL_TYPES = ("attachedtemplate", "oleobject", "frame", "subdocument", "afchunk", "package",
                          "control", "vbaproject", "activex")


def docx_active_content(file_bytes: bytes) -> list[str]:
    """ADR-046: active / remote content in an OOXML package: remote template
    (attachedTemplate, NTLM leak), altChunk (HTML / RTF import), OLE objects,
    ActiveX, macros, frames / sub-documents, and External relationships with a
    non-web scheme (file:, UNC). Hyperlinks to http(s)/mailto are normal."""
    import re
    out: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            for info in zf.infolist():
                low = info.filename.lower()
                if low.endswith("vbaproject.bin") or low.startswith("word/activex/"):
                    out.append(f"macro / ActiveX part {info.filename}")
                elif low.startswith("word/embeddings/") and "oleobject" in low:
                    out.append(f"embedded OLE object {info.filename}")
                if not low.endswith(".rels"):
                    continue
                try:
                    with zf.open(info) as fh:
                        rels = fh.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
                except Exception:
                    continue
                for rel in re.findall(r"<Relationship\b[^>]*>", rels, re.I):
                    typ = (re.search(r'Type="([^"]*)"', rel) or [None, ""])[1].rsplit("/", 1)[-1].lower()
                    target = (re.search(r'Target="([^"]*)"', rel) or [None, ""])[1]
                    external = bool(re.search(r'TargetMode="External"', rel, re.I))
                    if typ in _DOCX_ACTIVE_REL_TYPES and (external or typ in ("afchunk", "vbaproject", "control")):
                        out.append(f"{typ} relationship -> {target[:80]}")
                    elif external and typ != "hyperlink" and typ not in ("image",):
                        out.append(f"external {typ} relationship -> {target[:80]}")
                    elif external:
                        m = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):", target)
                        if target.startswith("\\\\") or (m and m.group(1).lower() not in ("http", "https", "mailto", "tel")):
                            out.append(f"external {typ} with scheme {(m.group(1) if m else 'UNC')!r}")
                if len(out) >= 20:
                    break
    except Exception:
        return out
    return out


def yara_scan(file_bytes: bytes, file_type: str | None = None, doc=None) -> list[ScanFinding]:
    """Scan file bytes with embedded YARA rules.

    Returns list of findings with refined severity (High vs Medium).

    ADR-039 P0-2 scoping:
    - PDF action rules (/JS, /JavaScript, /Launch, /RichMedia, /EmbeddedFiles,
      /XFA, /AA) stay High only when the key is confirmed in a decompressed
      object dictionary; unconfirmed raw-byte hits are kept as Informational
      evidence. Keys found only inside compressed object streams are added
      (new coverage). On non-PDF files these rules are Informational.
    - VBA / DDEAUTO / ZIP traversal rules only match ZIP/OLE containers (rule
      conditions); DDE fields are also checked in decompressed DOCX XML.
    """
    if file_type is None:
        try:
            file_type = magic_byte_check(file_bytes)[0]
        except Exception:
            file_type = None
    raw = _yara_raw_scan(file_bytes)

    confirmed: set[str] = set()
    unparseable = False
    if file_type == "pdf":
        keys = pdf_action_keys(file_bytes, doc=doc)
        if keys is None:
            unparseable = True  # cannot confirm -> fail closed (raw hits stay High)
        else:
            confirmed = keys

    findings: list[ScanFinding] = []
    raw_rules: set[str] = set()
    for f in raw:
        rule = f.rule_id[len("YARA_"):].lower()
        raw_rules.add(rule)
        if rule in PDF_ACTION_RULES:
            keys = PDF_ACTION_RULES[rule]
            if file_type == "pdf" and unparseable:
                f.description = f"{f.description} (PDF not parseable: raw hit kept)"
            elif file_type == "pdf" and any(k in confirmed for k in keys):
                f.description = f"{f.description} (confirmed in object dictionary)"
            else:
                f.severity = "Informational"
                f.description = (
                    f"{f.description} (raw-byte match not confirmed in any object dictionary)"
                    if file_type == "pdf" else f"{f.description} (not a PDF container)"
                )
        findings.append(f)

    # Keys present only in decompressed object dictionaries (e.g. inside a
    # compressed object stream): the raw layer could not see them.
    if file_type == "pdf":
        for rule, keys in PDF_ACTION_RULES.items():
            hit = [k for k in keys if k in confirmed]
            if hit and rule not in raw_rules:
                findings.append(ScanFinding(
                    rule_id=f"YARA_{rule.upper()}",
                    stage="yara",
                    scan_layer="yara",
                    severity="High",
                    description=f"PDF /{hit[0]} confirmed in decompressed object dictionary",
                    matched_strings=[f"/{k}" for k in hit],
                ))

    if file_type == "pdf":
        dangerous = pdf_dangerous_actions(file_bytes)
        if dangerous:
            findings.append(ScanFinding(
                rule_id="PDF_DANGEROUS_ACTION",
                stage="yara",
                scan_layer="structural",
                severity="High",
                description="; ".join(dangerous[:5]),
                matched_strings=dangerous[:10],
            ))

    if file_type == "docx":
        active = docx_active_content(file_bytes)
        if active:
            findings.append(ScanFinding(
                rule_id="DOCX_ACTIVE_CONTENT",
                stage="yara",
                scan_layer="structural",
                severity="High",
                description="; ".join(active[:5]),
                matched_strings=active[:10],
            ))

    if file_type == "docx" and "dde_auto_high" not in raw_rules and _docx_dde_fields(file_bytes):
        findings.append(ScanFinding(
            rule_id="YARA_DDE_AUTO_HIGH",
            stage="yara",
            scan_layer="yara",
            severity="High",
            description="DDE/DDEAUTO field in decompressed DOCX XML",
            matched_strings=["DDEAUTO"],
        ))
    return findings


def _yara_raw_scan(file_bytes: bytes) -> list[ScanFinding]:
    """Raw-byte YARA pass (signal layer)."""
    findings: list[ScanFinding] = []
    try:
        rules = _get_yara_rules()
        matches = rules.match(data=file_bytes)
        for match in matches:
            matched_strings = []
            for sm in match.strings:
                try:
                    data = sm.data if hasattr(sm, "data") else str(sm)
                    matched_strings.append(
                        data.decode("utf-8", errors="replace")[:100]
                        if isinstance(data, bytes)
                        else str(data)[:100]
                    )
                except Exception:
                    matched_strings.append(str(sm)[:100])

            # Get severity from rule metadata, default to High
            severity = "High"
            try:
                meta = match.meta
                if "severity" in meta:
                    severity = str(meta["severability"] if hasattr(meta, "severability") else meta.get("severity", "High"))
            except Exception:
                pass

            findings.append(ScanFinding(
                rule_id=f"YARA_{match.rule.upper()}",
                stage="yara",
                scan_layer="yara",
                severity=severity,
                description=f"YARA rule matched: {match.rule}",
                matched_strings=matched_strings[:5],
            ))
    except Exception as exc:
        # ADR-046: fail CLOSED - a scanner error used to return "no findings"
        findings.append(ScanFinding(
            rule_id="SCAN_ERROR",
            stage="yara",
            scan_layer="yara",
            severity="High",
            description=f"YARA scan failed: {type(exc).__name__}",
        ))

    return findings


# --- Step 4: Structural Parse Check (runs even on no-findings branch) ---

def structural_parse_check(file_bytes: bytes, file_type: str, doc=None) -> Optional[ScanFinding]:
    """Validate that the file can be structurally parsed.

    For PDF: if a pymupdf doc handle is provided, iterate pages with
    page.read_contents() on that handle. Otherwise fall back to pikepdf/pymupdf.
    For DOCX: defusedxml parse of word/document.xml.
    For text: no structural check needed.

    Returns finding if parsing fails, None if safe.
    """
    if file_type == "pdf":
        # If a pymupdf doc handle is already open (from intake), use it.
        if doc is not None:
            try:
                for page in doc:
                    _ = page.read_contents()
                return None  # structural check passed
            except Exception as exc:
                return ScanFinding(
                    rule_id="PDF_STRUCTURAL_INVALID",
                    stage="structural",
                    scan_layer="structural",
                    severity="High",
                    description=f"PDF structural validation failed: {exc}",
                )
        # No doc handle provided — fall back to pikepdf/pymupdf
        try:
            with pikepdf.open(io.BytesIO(file_bytes)) as pdf:
                _ = pdf.pages
                for page in pdf.pages:
                    _ = page.get_contents()
            return None  # pikepdf succeeded
        except pikepdf.PasswordError:
            return ScanFinding(
                rule_id="PDF_PASSWORD_PROTECTED",
                stage="structural",
                scan_layer="structural",
                severity="High",
                description="PDF is password-protected (detected during structural parse)",
            )
        except Exception:
            # pikepdf failed — try pymupdf as fallback before blocking
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                if doc.page_count == 0:
                    doc.close()
                    return ScanFinding(
                        rule_id="PDF_STRUCTURAL_INVALID",
                        stage="structural",
                        scan_layer="structural",
                        severity="High",
                        description="PDF has zero pages",
                    )
                doc.close()
                return None  # pymupdf succeeded
            except Exception as exc:
                return ScanFinding(
                    rule_id="PDF_STRUCTURAL_INVALID",
                    stage="structural",
                    scan_layer="structural",
                    severity="High",
                    description=f"PDF structural validation failed: {exc}",
                )

    elif file_type == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                if "word/document.xml" not in zf.namelist():
                    return ScanFinding(
                        rule_id="DOCX_MISSING_DOCUMENT_XML",
                        stage="structural",
                        scan_layer="structural",
                        severity="High",
                        description="DOCX missing word/document.xml",
                    )
                xml_content = zf.read("word/document.xml")
                DefusedET.fromstring(xml_content)
        except zipfile.BadZipFile:
            return ScanFinding(
                rule_id="DOCX_BAD_ZIP",
                stage="structural",
                scan_layer="structural",
                severity="High",
                description="DOCX is not a valid ZIP archive",
            )
        except DefusedET.ParseError as exc:
            return ScanFinding(
                rule_id="DOCX_XML_INVALID",
                stage="structural",
                scan_layer="structural",
                severity="High",
                description=f"DOCX document.xml is not valid XML: {exc}",
            )
        except Exception as exc:
            return ScanFinding(
                rule_id="DOCX_STRUCTURAL_INVALID",
                stage="structural",
                scan_layer="structural",
                severity="High",
                description=f"DOCX structural validation failed: {exc}",
            )

    return None


# --- Step 4b: Targeted CDR (Medium findings only) ---

def cdr_reconstruct_pdf_targeted(file_bytes: bytes) -> tuple[bytes, str, bool]:
    """Targeted PDF sanitization: preserve the text layer.

    Removes page annotations ONLY (ADR-039 P2-14). It is dormant for PDFs
    while every PDF Medium rule is Informational (no PDF Medium finding
    triggers CDR); /Metadata and /AcroForm are not stripped.
    Does NOT touch: /JavaScript, /OpenAction, /Launch, /RichMedia, /EmbeddedFile, /XFA, /AA
    (Those are High severity and should have been blocked already)

    Returns (sanitized_bytes, method, applied).
    """
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")

    # Remove annotations from each page (Medium: safe to strip)
    for page in doc:
        annots = page.annots()
        if annots:
            for annot in annots:
                try:
                    page.delete_annot(annot)
                except Exception:
                    pass

    buf = io.BytesIO()
    doc.save(buf, deflate=True, garbage=4)
    doc.close()
    return buf.getvalue(), "pdf_targeted_sanitize", True


def cdr_reconstruct_docx(file_bytes: bytes) -> tuple[bytes, str, bool]:
    """CDR for DOCX: extract plain text only, strip all active content.

    Removes VBA macros, DDE fields, embedded objects, external links,
    custom properties, and all OOXML active content.
    """
    import zipfile
    from xml.etree import ElementTree as ET

    text_parts: list[str] = []

    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            if "word/document.xml" in zf.namelist():
                xml_content = zf.read("word/document.xml")
                root = ET.fromstring(xml_content)
                for t in root.iter():
                    if t.tag.endswith("}t") or t.tag == "t":
                        if t.text:
                            text_parts.append(t.text)

            for name in zf.namelist():
                if name.startswith("word/header") and name.endswith(".xml"):
                    try:
                        xml_content = zf.read(name)
                        root = ET.fromstring(xml_content)
                        for t in root.iter():
                            if t.tag.endswith("}t") or t.tag == "t":
                                if t.text:
                                    text_parts.append(t.text)
                    except Exception:
                        pass
    except Exception:
        pass

    clean_text = "\n".join(text_parts)
    return clean_text.encode("utf-8"), "docx_to_clean_text", True


def cdr_reconstruct_pdf_full(file_bytes: bytes, dpi: int = 200) -> tuple[bytes, str, bool]:
    """Full CDR for PDF: render each page at DPI, produce image-only PDF.

    Destroys text layer, JavaScript, annotations, embedded files,
    and all active content. Fallback when targeted sanitization fails.
    """
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    output = pymupdf.open()

    for page in doc:
        pix = page.get_pixmap(dpi=dpi)
        new_page = output.new_page(width=pix.width, height=pix.height)
        new_page.insert_image(pix.irect, stream=pix.tobytes("png"))

    buf = io.BytesIO()
    output.save(buf, deflate=True)
    output.close()
    doc.close()
    return buf.getvalue(), f"pdf_to_images_{dpi}dpi", True


# --- Main scan pipeline ---

def scan_file(file_bytes: bytes, cfg=config, sha256: str | None = None, doc=None) -> SanitizedArtifact:
    """Run the scanner pipeline with conditional CDR.

    Refined flow:
    1. Magic-Byte Check → detect file type
    2. Encryption Check → reject password-protected/corrupt PDFs (422)
    3. Zip-Bomb Guard → reject archive bombs & path traversal
    4. YARA Scan → classify findings as High (quarantine) or Medium (strip)
    5. Structural Parse Check → even on no-findings, validate parseability
    6. CDR Reconstruction (conditional) → only for Medium findings

    Returns a SanitizedArtifact safe for OCR/LLM consumption.
    """
    import time

    if sha256 is None:
        sha256 = hashlib.sha256(file_bytes).hexdigest()
    raw_sha256 = sha256  # immutable hash of original upload
    original_size = len(file_bytes)
    findings: list[ScanFinding] = []
    infected = False
    threat_name: Optional[str] = None

    # Step 1: Magic-Byte Check
    file_type, magic_finding, _ = magic_byte_check(file_bytes)
    if magic_finding:
        findings.append(magic_finding)
        infected = True
        threat_name = magic_finding.rule_id
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=0,
            sanitized_bytes=b"",
            scan_engine="yara+cdr",
            infected=infected,
            threat_name=threat_name,
            findings=findings,
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Step 2: Encryption Check (before YARA can't see inside)
    # Skip if doc was already opened and checked in intake()
    if doc is None:
        enc_finding = encryption_check(file_bytes, file_type)
        if enc_finding:
            findings.append(enc_finding)
            infected = True
            threat_name = enc_finding.rule_id
            return SanitizedArtifact(
                sha256=sha256,
                raw_sha256=raw_sha256,
                file_type=file_type,
                original_size=original_size,
                sanitized_size=0,
                sanitized_bytes=b"",
                scan_engine="yara+cdr",
                infected=infected,
                threat_name=threat_name,
                findings=findings,
                cdr_applied=False,
                cdr_method=None,
                scanned_at=time.time(),
            )

    # Step 3: Zip-Bomb Guard (DOCX only)
    zip_finding = zip_bomb_guard(file_bytes, file_type, cfg)
    if zip_finding:
        findings.append(zip_finding)
        infected = True
        threat_name = zip_finding.rule_id
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=0,
            sanitized_bytes=b"",
            scan_engine="yara+cdr",
            infected=infected,
            threat_name=threat_name,
            findings=findings,
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Step 3b: Injection pattern scan for DOCX metadata/link targets
    if file_type == "docx":
        injection_findings = _scan_docx_for_injection(file_bytes)
        findings.extend(f for f in injection_findings if f.severity != "High")
        injection_findings = [f for f in injection_findings if f.severity == "High"]
        if injection_findings:
            findings.extend(injection_findings)
            infected = True
            threat_name = injection_findings[0].rule_id
            return SanitizedArtifact(
                sha256=sha256,
                raw_sha256=raw_sha256,
                file_type=file_type,
                original_size=original_size,
                sanitized_size=0,
                sanitized_bytes=b"",
                scan_engine="yara+cdr",
                infected=infected,
                threat_name=threat_name,
                findings=findings,
                cdr_applied=False,
                cdr_method=None,
                scanned_at=time.time(),
            )

    # Step 4: YARA scan
    yara_findings = yara_scan(file_bytes, file_type=file_type, doc=doc)
    findings.extend(yara_findings)

    high_findings = [f for f in yara_findings if f.severity == "High"]
    medium_findings = [f for f in yara_findings if f.severity == "Medium"]
    # Informational findings: record only, add 0 to suspicion, no CDR

    # High-severity findings → BLOCKED (quarantine, never strip)
    if high_findings:
        infected = True
        threat_name = high_findings[0].rule_id
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=0,
            sanitized_bytes=b"",
            scan_engine="yara+cdr",
            infected=infected,
            threat_name=threat_name,
            findings=findings,
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Step 5: Structural Parse Check — runs even on No findings branch
    # This catches malformed/corrupt files that YARA missed
    struct_finding = structural_parse_check(file_bytes, file_type, doc=doc)
    if struct_finding:
        findings.append(struct_finding)
        infected = True
        threat_name = struct_finding.rule_id
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=0,
            sanitized_bytes=b"",
            scan_engine="yara+cdr",
            infected=infected,
            threat_name=threat_name,
            findings=findings,
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Step 6: CDR Reconstruction — CONDITIONAL
    # No findings → skip CDR entirely, keep original bytes (text layer intact)
    if not findings:
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=original_size,
            sanitized_bytes=file_bytes,
            scan_engine="yara+cdr",
            infected=False,
            threat_name=None,
            findings=[],
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Only Informational findings → no CDR, just record them
    if not medium_findings:
        return SanitizedArtifact(
            sha256=sha256,
            raw_sha256=raw_sha256,
            file_type=file_type,
            original_size=original_size,
            sanitized_size=original_size,
            sanitized_bytes=file_bytes,
            scan_engine="yara+cdr",
            infected=False,
            threat_name=None,
            findings=findings,
            cdr_applied=False,
            cdr_method=None,
            scanned_at=time.time(),
        )

    # Medium findings only → apply targeted sanitization
    cdr_applied = False
    cdr_method = None
    sanitized_bytes = file_bytes

    if file_type == "pdf" and cfg.cdr_reconstruct_pdf:
        try:
            sanitized_bytes, cdr_method, cdr_applied = cdr_reconstruct_pdf_targeted(file_bytes)
        except Exception as exc:
            # ADR-041 A5: never rasterise (that destroys the text layer the
            # witness needs). Keep the original bytes + Medium CDR_FAILED -> REVIEW.
            # cdr_reconstruct_pdf_full is kept but no longer called here.
            sanitized_bytes, cdr_method, cdr_applied = file_bytes, "cdr_failed_original_kept", False
            findings.append(ScanFinding(
                rule_id="CDR_FAILED", stage="cdr", scan_layer="cdr", severity="Medium",
                description=f"targeted CDR failed, original kept: {exc}"[:200],
            ))
    elif file_type == "docx" and cfg.cdr_reconstruct_docx:
        sanitized_bytes, cdr_method, cdr_applied = cdr_reconstruct_docx(file_bytes)
    else:
        sanitized_bytes = file_bytes
        cdr_method = "passthrough"
        cdr_applied = False

    return SanitizedArtifact(
        sha256=sha256,
        raw_sha256=raw_sha256,
        file_type=file_type,
        original_size=original_size,
        sanitized_size=len(sanitized_bytes),
        sanitized_bytes=sanitized_bytes,
        scan_engine="yara+cdr",
        infected=infected,
        threat_name=threat_name,
        findings=findings,
        cdr_applied=cdr_applied,
        cdr_method=cdr_method,
        scanned_at=time.time(),
    )


# --- Legacy compatibility functions ---

def scan_stub(file_bytes: bytes) -> tuple[bool, Optional[str], dict]:
    """Legacy stub — kept for backward compatibility."""
    result = scan_file(file_bytes)
    payload = {
        "engine": "yara+cdr",
        "method": "pipeline",
        "findings": [f.rule_id for f in result.findings],
        "infected": result.infected,
        "cdr_applied": result.cdr_applied,
    }
    return result.infected, result.threat_name, payload


def scan_clamav(file_bytes: bytes) -> tuple[bool, Optional[str], dict]:
    """Legacy clamav wrapper — now delegates to yara+cdr pipeline."""
    result = scan_file(file_bytes)
    payload = {
        "engine": "yara+cdr",
        "method": "pipeline",
        "clamav_fallback": True,
        "infected": result.infected,
        "threat_name": result.threat_name,
        "findings": [f.rule_id for f in result.findings],
    }
    return result.infected, result.threat_name, payload


def scan_file_legacy(file_bytes: bytes, sha256: str, file_type: str):
    """Legacy interface returning ScanResult-like dict."""
    result = scan_file(file_bytes)
    from app.schemas import ScanResult
    return ScanResult(
        sha256=sha256,
        file_type=file_type,
        scan_engine=result.scan_engine,
        infected=result.infected,
        threat_name=result.threat_name,
        payload={
            "findings": [f.rule_id for f in result.findings],
            "cdr_applied": result.cdr_applied,
            "cdr_method": result.cdr_method,
        },
    )
