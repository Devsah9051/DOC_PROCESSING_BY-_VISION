"""Stage 1 pre-checks in the target order (ADR-041 Phase A1).

First failure wins. Order (docs/architecture/EGCA_TARGET_ARCHITECTURE.md §4):
  1 size cap (max_bytes)                      -> REJECTED file_exceeds_max_bytes
  2 empty / too small (< 32 bytes or blank)   -> REJECTED empty_file
  3 filename -> safe basename                 -> REJECTED unsafe_filename only if nothing remains
  4 extension allowlist                       -> REJECTED unsupported_extension
  5 extension <-> content consistency         -> REJECTED type_mismatch
  6 type structure: DOCX ZIP/parts/../ ; TXT BOM + binary ratio
                                              -> REJECTED corrupt_zip | not_docx | binary_text
                                                 BLOCKED zip_path_traversal
The original filename is kept ONLY for the audit payload.
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from typing import Optional

MIN_BYTES = 32
MAX_NAME_CHARS = 200
BINARY_CONTROL_RATIO = 0.10
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


@dataclass
class PrecheckResult:
    outcome: Optional[str]          # None = passed; else REJECTED / BLOCKED
    reason: str = ""
    filename: str = ""              # sanitised basename
    original_filename: str = ""
    content_type: str = ""          # "pdf" | "docx" | "text" | "unknown"
    text_encoding: Optional[str] = None  # TXT: utf-8 | utf-8-sig | utf-16-le | utf-16-be
    detail: str = ""


def sanitize_filename(name: str) -> str:
    """Reduce to a safe basename: strip directories (/ and \\), drive letters and
    '..', NFC-normalise, drop control characters, cap at 200 characters (the
    extension is preserved when truncating)."""
    s = unicodedata.normalize("NFC", str(name or ""))
    s = _CONTROL_RE.sub("", s)
    s = s.replace("\\", "/").split("/")[-1]
    s = _DRIVE_RE.sub("", s)
    s = s.replace("..", "")
    s = s.strip().strip(".").strip()
    if len(s) > MAX_NAME_CHARS:
        stem, ext = os.path.splitext(s)
        s = stem[: MAX_NAME_CHARS - len(ext)] + ext
    return s


def sniff(file_bytes: bytes) -> tuple[str, Optional[str]]:
    """(content type, text encoding) from magic bytes / BOM."""
    if file_bytes.startswith(b"%PDF-"):
        return "pdf", None
    from stages.s1_image import sniff_image
    if sniff_image(file_bytes):
        return "image", None
    if file_bytes.startswith(b"PK\x03\x04"):
        return "zip", None
    if file_bytes.startswith(b"\xef\xbb\xbf"):
        return "text", "utf-8-sig"
    if file_bytes.startswith(b"\xff\xfe"):
        return "text", "utf-16-le"
    if file_bytes.startswith(b"\xfe\xff"):
        return "text", "utf-16-be"
    try:
        file_bytes.decode("utf-8")
        return "text", "utf-8"
    except UnicodeDecodeError:
        return "unknown", None


def decode_text(file_bytes: bytes, encoding: str) -> str:
    codec = {"utf-16-le": "utf-16", "utf-16-be": "utf-16"}.get(encoding, encoding)
    return file_bytes.decode(codec)


EXT_TYPE = {".pdf": "pdf", ".docx": "docx", ".txt": "text",
            # ADR-047: scanned / photographed resumes, converted to PDF in Stage 1
            ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image", ".bmp": "image"}


def precheck(file_bytes: bytes, filename: str, cfg) -> PrecheckResult:
    original = filename or ""
    res = PrecheckResult(outcome=None, original_filename=original)

    # 1 size cap
    if len(file_bytes) > cfg.max_bytes:
        res.outcome, res.reason = "REJECTED", "file_exceeds_max_bytes"
        return res
    # 2 empty / too small
    if len(file_bytes) < MIN_BYTES or not file_bytes.strip():
        res.outcome, res.reason = "REJECTED", "empty_file"
        return res
    # 3 filename -> basename
    safe = sanitize_filename(original)
    res.filename = safe
    stem, ext = os.path.splitext(safe)
    if not safe or not stem.strip():
        res.outcome, res.reason = "REJECTED", "unsafe_filename"
        return res
    # 4 extension allowlist
    ext = ext.lower()
    allowed = [e.lower() for e in getattr(cfg, "allowed_extensions", [".pdf", ".docx", ".txt"])]
    if ext not in allowed:
        res.outcome, res.reason = "REJECTED", "unsupported_extension"
        res.detail = ext or "(none)"
        return res
    # 5 extension <-> content
    kind, enc = sniff(file_bytes)
    expected = EXT_TYPE.get(ext)
    actual = "docx" if kind == "zip" else kind
    if expected == "text" and kind == "unknown":
        res.outcome, res.reason = "REJECTED", "binary_text"
        return res
    if expected != actual:
        res.outcome, res.reason = "REJECTED", "type_mismatch"
        res.detail = f"extension={ext} content={kind}"
        res.content_type = actual
        return res
    res.content_type = expected
    # 6 type-specific structure
    if expected == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile:
            res.outcome, res.reason = "REJECTED", "corrupt_zip"
            return res
        for n in names:
            norm = n.replace("\\", "/")
            if norm.startswith("/") or any(part == ".." for part in norm.split("/")):
                res.outcome, res.reason = "BLOCKED", "zip_path_traversal"
                res.detail = n[:120]
                return res
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            res.outcome, res.reason = "REJECTED", "not_docx"
            return res
    if expected == "text":
        try:
            text = decode_text(file_bytes, enc or "utf-8")
        except Exception:
            res.outcome, res.reason = "REJECTED", "binary_text"
            return res
        if text:
            ctrl = sum(1 for c in text if (ord(c) < 32 and c not in "\t\n\r\f") or c == "�")
            if ctrl / len(text) > BINARY_CONTROL_RATIO:
                res.outcome, res.reason = "REJECTED", "binary_text"
                return res
        if not text.strip():
            res.outcome, res.reason = "REJECTED", "empty_file"
            return res
        res.text_encoding = enc
    return res
