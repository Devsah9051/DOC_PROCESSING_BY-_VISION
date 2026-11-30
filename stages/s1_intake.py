from __future__ import annotations

import hashlib
import io
import os
import re
import time
import zipfile
from dataclasses import dataclass, field
from typing import Optional

import pymupdf

from app.config import config
from app.db import cache_get, get_version, get_version_by_sha256, register_version, cache_insert, scan_result_insert_full
from app.db import build_version_id, get_version_for_owner_sha256
from app.scanner import scan_file, SanitizedArtifact, ScanFinding, magic_byte_check

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
PDF_HEADER = b"%PDF-"
DOCX_HEADER = b"PK\x03\x04"

VALID_OUTCOMES = ("READY", "DUPLICATE", "REJECTED", "BLOCKED", "FAILED", "EXPIRED")


class Stage1Error(Exception):
    """Fatal intake failure (programming error / unexpected)."""


@dataclass
class IntakeContext:
    outcome: str
    sha256: str
    size_bytes: int
    filename: str
    file_type: str
    track: str
    job: Optional[str] = None  # job id (nullable; spec §5.3 key component)
    version_id: str = ""
    version_seq: int = 0
    uploaded_at: float = 0.0
    quarantine_pointer: Optional[str] = None
    page_count: int = 0
    encrypted: bool = False
    cache_hit: bool = False
    cached_output: Optional[dict] = None
    doc: object | None = None
    reason: str = ""
    # Scanner output (Stage 5.2 — synchronous scan + CDR)
    sanitized_artifact: Optional[SanitizedArtifact] = None
    scan_findings: list[ScanFinding] = field(default_factory=list)
    # ADR-041 A1: original (unsanitised) filename - audit payload only
    original_filename: str = ""
    text_encoding: Optional[str] = None


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_safe_filename(filename: str) -> bool:
    name = os.path.basename(filename)
    if not name or name in (".", ".."):
        return False
    return SAFE_NAME_RE.match(name) is not None


def detect_track(filename: str) -> str:
    name = filename.lower()
    if any(k in name for k in ("jd", "job", "description", "position", "role", "vacancy")):
        return "job_description"
    return "resume"


# S1-2: scan DOCX link targets + metadata for injection text (reuse Stage 2 patterns)
DOCX_INJECTION_PATTERNS = [
    r"ignore\s+all\s+previous\s+instructions",
    r"disregard\s+all\s+prior\s+instructions",
    r"system\s*[:]",
    r"you\s+are\s+now\s+a",
    r"jailbreak",
    r"prompt\s+injection",
    r"override\s+safety",
    r"forget\s+everything",
    r"new\s+instructions\s*[:]",
]


def _scan_docx_parts_for_injection(file_bytes: bytes) -> list[ScanFinding]:
    """Scan DOCX document.xml, headers, and core props for injection patterns."""
    import re
    findings: list[ScanFinding] = []
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            parts_to_scan = []
            for name in zf.namelist():
                if name == "word/document.xml":
                    parts_to_scan.append(("word/document.xml", zf.read(name)))
                elif name.startswith("word/header") and name.endswith(".xml"):
                    try:
                        parts_to_scan.append((name, zf.read(name)))
                    except Exception:
                        pass
                elif name == "docProps/core.xml":
                    try:
                        parts_to_scan.append(("docProps/core.xml", zf.read(name)))
                    except Exception:
                        pass
            for part_name, content in parts_to_scan:
                try:
                    text = content.decode("utf-8", errors="replace")
                except Exception:
                    continue
                for pat in DOCX_INJECTION_PATTERNS:
                    if re.search(pat, text, re.IGNORECASE):
                        findings.append(ScanFinding(
                            rule_id="DOCX_INJECTION_PATTERN",
                            stage="injection",
                            scan_layer="docx_metadata",
                            severity="High",
                            description=f"Injection pattern detected in {part_name}",
                            matched_strings=[pat],
                        ))
                        break  # one finding per part
    except zipfile.BadZipFile:
        pass
    return findings


def _build_version_id(sha256: str, seq: int, owner: str = "") -> str:
    # same recipe as app.db.register_version (owner-aware, ADR-045 / ADR-044 D1)
    return build_version_id(sha256, owner, seq)


def _stale_as_of(cached, uploaded_at) -> bool:
    """A cached output sealed with another day's as_of is not valid for this
    upload (R8 / "Present" durations use as_of): treat it as a cache miss."""
    try:
        cached_as_of = (cached or {}).get("as_of") if isinstance(cached, dict) else getattr(cached, "as_of", None)
    except Exception:
        return False
    if not cached_as_of:
        return False  # pre-1.2.0 rows carry no as_of: keep the old behaviour
    from stages.s4_structure import as_of_from_uploaded_at
    today = as_of_from_uploaded_at(uploaded_at)
    return today is not None and str(cached_as_of) != today.isoformat()


def intake(file_bytes: bytes, filename: str, upload_id: str, cfg=config, job: Optional[str] = None) -> IntakeContext:
    sha = sha256_of(file_bytes)
    size_bytes = len(file_bytes)
    uploaded_at = time.time()
    raw_findings: list[ScanFinding] = []

    # ADR-041 A1: target check order (size, empty, filename, extension,
    # extension<->content, type structure) - first failure wins.
    from stages.s1_precheck import precheck, decode_text
    pre = precheck(file_bytes, filename, cfg)
    original_filename = filename
    filename = pre.filename or os.path.basename(str(filename or ""))
    track = detect_track(filename)
    if pre.outcome is not None:
        findings = []
        if pre.outcome == "BLOCKED":
            findings.append(ScanFinding(
                rule_id=pre.reason.upper(), stage="zip", scan_layer="zip", severity="High",
                description=f"{pre.reason}: {pre.detail}"[:200],
            ))
        return IntakeContext(
            outcome=pre.outcome, sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=pre.content_type or "unknown", track=track,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            reason=pre.reason, scan_findings=findings,
            original_filename=original_filename,
        )
    file_type = pre.content_type
    scan_bytes = file_bytes
    if file_type == "text" and pre.text_encoding not in (None, "utf-8"):
        # UTF-8 BOM / UTF-16: downstream stages read normalised UTF-8 text
        scan_bytes = decode_text(file_bytes, pre.text_encoding).encode("utf-8")

    # Derive job from filename for job_description track (spec §5.3 key: owner+job+track)
    if job is None and track == "job_description":
        stem = os.path.splitext(os.path.basename(filename))[0]
        job = stem or None

    # 2.1 safe filename (legacy strict check kept for callers of is_safe_filename;
    # intake now sanitises to a basename in precheck - ADR-041 A1)
    if False and not is_safe_filename(filename):
        return IntakeContext(
            outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            reason="unsafe_filename",
        )

    # 2.1 size cap
    if size_bytes > cfg.max_bytes:
        return IntakeContext(
            outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            reason="file_exceeds_max_bytes",
        )

    # 2.1 file type
    if file_type == "unknown":
        return IntakeContext(
            outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            reason="unsupported_file_type",
        )

    # 2.1 %PDF- header + PDF object tree scan
    if file_type == "pdf":
        if not file_bytes.startswith(PDF_HEADER):
            return IntakeContext(
                outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason="not_a_pdf",
            )
        # Raw-byte scan for suspicious PDF objects
        # High-severity (always block): /JS, /JavaScript, /Launch, /EmbeddedFiles
        # Informational (audit only, do not block): /OpenAction (benign standard PDF key)
        high_severity_patterns = (b"/JS", b"/JavaScript", b"/Launch", b"/EmbeddedFiles")
        informational_patterns = (b"/OpenAction",)

        # Check high-severity patterns first — a match BLOCKS only when the key
        # is confirmed in a decompressed object dictionary (ADR-039 P0-2);
        # unconfirmed raw-byte hits stay as Informational raw-layer evidence.
        _confirmed_keys = None
        for pattern in high_severity_patterns:
            if pattern in file_bytes:
                pattern_name = pattern.decode("utf-8", errors="replace")
                if _confirmed_keys is None:
                    from app.scanner import pdf_action_keys
                    _confirmed_keys = pdf_action_keys(file_bytes)
                # None = not parseable -> cannot confirm -> fail closed (BLOCK)
                if _confirmed_keys is not None and pattern_name.lstrip("/") not in _confirmed_keys:
                    raw_findings.append(ScanFinding(
                        rule_id=f"SUSPICIOUS_PDF_OBJECT:{pattern_name}",
                        stage="magic",
                        scan_layer="raw",
                        severity="Informational",
                        description=f"Raw-byte {pattern_name} not confirmed in any object dictionary",
                        matched_strings=[pattern_name],
                    ))
                    continue
                raw_findings.append(ScanFinding(
                    rule_id=f"SUSPICIOUS_PDF_OBJECT:{pattern_name}",
                    stage="magic",
                    scan_layer="raw",
                    severity="High",
                    description=f"Suspicious PDF object detected: {pattern_name}",
                    matched_strings=[pattern_name],
                ))
                return IntakeContext(
                    outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                    file_type=file_type, track=track,
                    version_id="", version_seq=0, uploaded_at=uploaded_at,
                    reason=f"suspicious_pdf_object:{pattern_name}",
                    scan_findings=raw_findings,
                )

        # Check informational patterns — record finding but continue processing
        for pattern in informational_patterns:
            if pattern in file_bytes:
                pattern_name = pattern.decode("utf-8", errors="replace")
                raw_findings.append(ScanFinding(
                    rule_id=f"SUSPICIOUS_PDF_OBJECT:{pattern_name}",
                    stage="magic",
                    scan_layer="raw",
                    severity="Informational",
                    description=f"Informational PDF object detected: {pattern_name}",
                    matched_strings=[pattern_name],
                ))

    # ZIP bomb check (DOCX is a ZIP) — always runs, independent of scan_enabled
    if file_type == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                entries = zf.infolist()
                if len(entries) > cfg.max_zip_entries:
                    raw_findings.append(ScanFinding(
                        rule_id="ZIP_ENTRY_COUNT",
                        stage="zip",
                        scan_layer="zip",
                        severity="High",
                        description=f"Too many ZIP entries: {len(entries)} > {cfg.max_zip_entries}",
                    ))
                    return IntakeContext(
                        outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                        file_type=file_type, track=track,
                        version_id="", version_seq=0, uploaded_at=uploaded_at,
                        reason="archive_bomb",
                        scan_findings=raw_findings,
                    )
                total_compressed = sum(i.compress_size for i in entries)
                total_uncompressed = sum(i.file_size for i in entries)
                if total_compressed > 0:
                    ratio = total_uncompressed / total_compressed
                    if ratio > cfg.max_compression_ratio:
                        raw_findings.append(ScanFinding(
                            rule_id="ZIP_BOMB_RATIO",
                            stage="zip",
                            scan_layer="zip",
                            severity="High",
                            description=f"Compression ratio {ratio:.1f}x > {cfg.max_compression_ratio}x",
                        ))
                        return IntakeContext(
                            outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                            file_type=file_type, track=track,
                            version_id="", version_seq=0, uploaded_at=uploaded_at,
                            reason="archive_bomb",
                            scan_findings=raw_findings,
                        )
                for entry in entries:
                    if ".." in entry.filename or entry.filename.startswith("/"):
                        raw_findings.append(ScanFinding(
                            rule_id="ZIP_PATH_TRAVERSAL",
                            stage="zip",
                            scan_layer="zip",
                            severity="High",
                            description=f"Path traversal in ZIP entry: {entry.filename}",
                        ))
                        return IntakeContext(
                            outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                            file_type=file_type, track=track,
                            version_id="", version_seq=0, uploaded_at=uploaded_at,
                            reason="archive_bomb",
                            scan_findings=raw_findings,
                        )
                    # S1-1: encrypted DOCX entries (password flag bit 0)
                    if entry.flag_bits & 0x1:
                        raw_findings.append(ScanFinding(
                            rule_id="DOCX_ENCRYPTED",
                            stage="encryption",
                            scan_layer="encryption",
                            severity="High",
                            description=f"DOCX entry is password-protected / encrypted: {entry.filename}",
                        ))
                        return IntakeContext(
                            outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                            file_type=file_type, track=track,
                            version_id="", version_seq=0, uploaded_at=uploaded_at,
                            reason="encrypted",
                            scan_findings=raw_findings,
                        )
                # S1-2: scan link targets + metadata for injection text
                injection_findings = _scan_docx_parts_for_injection(file_bytes)
                if injection_findings:
                    raw_findings.extend(injection_findings)
                    return IntakeContext(
                        outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                        file_type=file_type, track=track,
                        version_id="", version_seq=0, uploaded_at=uploaded_at,
                        reason="docx_injection_pattern",
                        scan_findings=raw_findings,
                    )
        except zipfile.BadZipFile:
            raw_findings.append(ScanFinding(
                rule_id="BAD_ZIP",
                stage="zip",
                scan_layer="zip",
                severity="High",
                description="DOCX file is not a valid ZIP archive",
            ))
            return IntakeContext(
                outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason="corrupt_zip",
                scan_findings=raw_findings,
            )

    # Open PDF once with pymupdf; use the same handle for encryption + structural checks
    doc = None
    page_count = 0
    encrypted = False
    if file_type == "pdf":
        try:
            doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        except Exception as exc:
            return IntakeContext(
                outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason=f"cannot_open: {exc}",
            )
        if doc.is_encrypted:
            doc.close()
            return IntakeContext(
                outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason="encrypted",
            )
        # Structural check: iterate pages with read_contents() on the same handle
        try:
            for page in doc:
                _ = page.read_contents()
        except Exception as exc:
            doc.close()
            return IntakeContext(
                outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason=f"page_read_failed: {exc}",
            )
        if doc.page_count > cfg.max_pages:
            doc.close()
            return IntakeContext(
                outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason="too_many_pages",
            )
        for page in doc:
            try:
                pix = page.get_pixmap(dpi=cfg.dpi)
            except Exception as exc:
                doc.close()
                return IntakeContext(
                    outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                    file_type=file_type, track=track,
                    version_id="", version_seq=0, uploaded_at=uploaded_at,
                    reason=f"page_render_failed: {exc}",
                )
            if pix.width * pix.height > cfg.max_pixels:
                doc.close()
                return IntakeContext(
                    outcome="REJECTED", sha256=sha, size_bytes=size_bytes, filename=filename,
                    file_type=file_type, track=track,
                    version_id="", version_seq=0, uploaded_at=uploaded_at,
                    reason="page_exceeds_max_pixels",
                )
        page_count = doc.page_count
        encrypted = bool(doc.is_encrypted)

    # 2.3 cache lookup (sha256 + versions)
    from app.hash import parser_build_id as _pbid
    cached = cache_get(sha, cfg.pipeline_version, cfg.rules_version, _pbid(cfg))
    if cached is not None and _stale_as_of(cached, uploaded_at):
        cached = None  # ADR-045 (D1): re-run instead of returning another day's as_of
    if cached is not None:
        return IntakeContext(
            outcome="DUPLICATE", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track, job=job,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            cache_hit=True, cached_output=cached,
            reason="cache_hit",
        )

    # 2.6 Synchronous scan + CDR (Section 5.2) — gated by scan_enabled
    artifact: Optional[SanitizedArtifact] = None
    scan_findings: list[ScanFinding] = []
    if cfg.scan_enabled:
        artifact = scan_file(scan_bytes, cfg, sha256=sha, doc=doc)
        scan_findings = [
            ScanFinding(
                rule_id=f.rule_id,
                stage=f.stage,
                scan_layer=f.scan_layer,
                severity=f.severity,
                description=f.description,
                matched_strings=f.matched_strings,
            )
            for f in artifact.findings
        ]

    if artifact is not None and artifact.infected:
        # Don't close doc yet — pipeline will handle it
        return IntakeContext(
            outcome="BLOCKED", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track,
            version_id="", version_seq=0, uploaded_at=uploaded_at,
            reason=f"scan_infected:{artifact.threat_name or 'unknown'}",
            sanitized_artifact=artifact,
            scan_findings=scan_findings,
            doc=doc,
        )

    # 2.4 version registry with compare-and-swap — only after ALL checks pass
    # A REJECTED/BLOCKED file must NOT leave a READY row in version_registry
    existing = get_version(upload_id, job, track)
    if existing is not None:
        version_id, version_seq = existing
    else:
        version_seq = 1
        version_id = _build_version_id(sha, version_seq, upload_id)
        try:
            registered = register_version(upload_id, job, track, version_seq, "READY", sha256=sha)
            if not registered:
                # ADR-045 (D1): this owner's own row first - never another owner's
                existing = get_version_for_owner_sha256(upload_id, sha, track)
                if existing is None:
                    # Legacy DBs (migration 003 not applied) still enforce
                    # UNIQUE(sha256, track): the only row is another upload's.
                    existing = get_version_by_sha256(sha, track)
                if existing is not None:
                    version_id, version_seq = existing
                else:
                    # Fallback to owner-based lookup (should not happen with sha256 constraint)
                    existing = get_version(upload_id, job, track)
                    if existing is not None:
                        version_id, version_seq = existing
                    else:
                        return IntakeContext(
                            outcome="EXPIRED", sha256=sha, size_bytes=size_bytes, filename=filename,
                            file_type=file_type, track=track, job=job,
                            version_id="", version_seq=0, uploaded_at=uploaded_at,
                            reason="version_register_failed",
                        )
        except Exception:
            return IntakeContext(
                outcome="EXPIRED", sha256=sha, size_bytes=size_bytes, filename=filename,
                file_type=file_type, track=track, job=job,
                version_id="", version_seq=0, uploaded_at=uploaded_at,
                reason="version_register_error",
            )

    if artifact is not None:
        # Combine raw pre-scan findings with scanner findings
        all_findings = raw_findings + scan_findings
        return IntakeContext(
            outcome="READY", sha256=sha, size_bytes=size_bytes, filename=filename,
            file_type=file_type, track=track, job=job,
            version_id=version_id, version_seq=version_seq, uploaded_at=uploaded_at,
            page_count=page_count, encrypted=encrypted,
            original_filename=original_filename, text_encoding=pre.text_encoding,
            cache_hit=False, cached_output=None, doc=doc,
            sanitized_artifact=artifact,
            scan_findings=all_findings,
        )

    # scan_enabled=False → clean passthrough, no CDR, no findings
    # Use original bytes as sanitized_bytes so downstream stages have something to process
    passthrough_artifact = SanitizedArtifact(
        sha256=sha,
        raw_sha256=sha,
        file_type=file_type,
        original_size=size_bytes,
        sanitized_size=len(scan_bytes),
        sanitized_bytes=scan_bytes,
        scan_engine="passthrough",
        infected=False,
        threat_name=None,
        findings=[],
        cdr_applied=False,
        cdr_method=None,
        scanned_at=uploaded_at,
    )
    return IntakeContext(
        outcome="READY", sha256=sha, size_bytes=size_bytes, filename=filename,
        file_type=file_type, track=track, job=job,
        version_id=version_id, version_seq=version_seq, uploaded_at=uploaded_at,
        page_count=page_count, encrypted=encrypted,
        original_filename=original_filename, text_encoding=pre.text_encoding,
        cache_hit=False, cached_output=None, doc=doc,
        sanitized_artifact=passthrough_artifact,
        scan_findings=[],
    )
