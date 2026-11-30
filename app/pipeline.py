from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import List, Optional

import pymupdf

from app.config import config
from app.db import cache_get, cache_insert, audit_insert, scan_result_insert_full
from app.hash import block_hash, clean_hash, record_hash, norm_hash, state_hash, idem_hash, original_sha256
from app.log import append_log, LogBatch, batching, flush_batch
from app.observability import get_correlation_id, record_stage
from app.schemas import (
    Phase1Output, Verdict, FileState, Finding, Status,
    IntakeOutcome, BlockRecord, SanitizedArtifact, ScanFinding,
)
from app.seal import seal_fields, seals_key_id, seals_since, signer_key_id
from stages.s1_intake import intake, Stage1Error
from stages.s2_verify import verify_pages, verify_pages_async
from stages.s3_govern import govern_pre, govern_post
from stages.s4_structure import extract_structure, StructureResult, as_of_from_uploaded_at, CONFIDENCE_MODEL
from stages.s5_normalise import raw_roles, taxonomy_version, load_taxonomy, normalise_tokens, build_output, write_cache, skill_candidates


def _now_ms() -> float:
    return time.perf_counter() * 1000.0


def _log_db_error(operation: str, exc: Exception) -> None:
    """Log DB error with correlation_id for observability."""
    try:
        cid = get_correlation_id()
    except Exception:
        cid = "unknown"
    append_log("DB_ERROR", {"operation": operation, "error": str(exc), "correlation_id": cid})


def json_dumps(obj) -> str:
    import json
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _word_records(items) -> list:
    out = []
    for it in items:
        out.append({
            "word_id": it.word_id,
            "page": it.page,
            "bbox": list(it.bbox),
            "text": it.text,
            "source": getattr(it, "source", "text_layer"),
            "visible": bool(getattr(it, "visible", True)),
            "flags": list(getattr(it, "flags", [])),
            "size": getattr(it, "size", None),
            "bold": getattr(it, "bold", None),
            "color": getattr(it, "color", None),
            "font": getattr(it, "font", None),
        })
    return out


# Classifications whose words make up clean_text (Section 3.11). MISMATCH,
# TEXT_SOURCE and NOT_VISIBLE words are excluded from every downstream stage.
# "VERIFIED" is the synthetic classification used for DOCX/TXT words.
CLEAN_CLASSIFICATIONS = frozenset({"CORROBORATED", "CORROBORATED_RENDER", "OCR_ONLY", "VERIFIED"})


@dataclass
class DownstreamWord:
    """Word record handed to Stages 4/5 (text-layer word or converted OcrBox)."""
    word_id: str
    page: int
    bbox: list
    text: str
    source: str = "text_layer"
    visible: bool = True
    flags: list = field(default_factory=list)
    classification: Optional[str] = None
    size: Optional[float] = None
    bold: Optional[bool] = None
    color: Optional[int] = None
    font: Optional[str] = None
    ocr_line: Optional[str] = None   # ADR-047: words of one OCR text-line box share it


def _ocr_box_to_word(ob, used_ids: set) -> DownstreamWord:
    """P0-3: convert an OcrBox (page, bbox, text, confidence) into a word record."""
    return _ocr_box_to_words(ob, used_ids)[0]


def _ocr_box_to_words(ob, used_ids: set) -> list:
    """ADR-047: one record PER WORD of an OCR line (x-range by character offset,
    the line's y-range), carrying the line's estimated size / bold. A whole OCR
    line used to be ONE record with no typography, so Stage 4 could not tell a
    heading from body text on a scanned resume and skills had no word ids."""
    text = str(ob.text or "")
    toks = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", text)] or [(text, 0, len(text))]
    x0, y0, x1, y1 = [float(c) for c in ob.bbox]
    per = (x1 - x0) / max(1, len(text))
    line_id = f"ocrl-{ob.page}-{round(x0)}-{round(y0)}"
    out = []
    for tok, a, b in toks:
        base = f"ocr-{ob.page}-{round(x0 + a * per)}-{round(y0)}"
        wid = base
        n = 1
        while wid in used_ids:
            wid = f"{base}-{n}"
            n += 1
        used_ids.add(wid)
        out.append(DownstreamWord(
            word_id=wid,
            page=ob.page,
            bbox=[round(x0 + a * per, 2), y0, round(x0 + b * per, 2), y1],
            text=tok,
            source="ocr",
            visible=True,
            flags=[],
            classification="OCR_ONLY",
            size=getattr(ob, "size", None),
            bold=getattr(ob, "bold", None),
            ocr_line=line_id,
        ))
    return out


from stages.s2_verify.verdict_engine import is_unreadable  # noqa: E402


def _clean_words(matched, ocr_only) -> list:
    """P0-2: only the words that make up clean_text go to Stages 4/5."""
    out = [
        w for w in matched
        if getattr(w, "classification", None) in CLEAN_CLASSIFICATIONS
        and bool(getattr(w, "visible", True))
        and not is_unreadable(w)
    ]
    used_ids = {w.word_id for w in out}
    for ob in ocr_only or []:
        if hasattr(ob, "word_id"):
            out.append(ob)  # already a word record
        else:
            out.extend(_ocr_box_to_words(ob, used_ids))
    return out


# Synthetic geometry for DOCX/TXT (no real layout): one text line per
# clean_text line, fixed pitch, ~6pt per character.
SYNTH_LINE_PITCH = 14.0
SYNTH_LINE_HEIGHT = 12.0
SYNTH_LEFT_MARGIN = 72.0
SYNTH_TOP_MARGIN = 72.0


def _synthetic_words(clean_text: str) -> list:
    """P0-5: deterministic pseudo-geometry for DOCX/TXT that preserves line
    breaks (real y per line) so Stage 4 sees >1 line and can find sections."""
    words: list = []
    wid = 0
    y = SYNTH_TOP_MARGIN
    for raw_line in clean_text.splitlines():
        line = raw_line.strip()
        if not line:
            y += SYNTH_LINE_PITCH  # blank line = vertical gap
            continue
        x = SYNTH_LEFT_MARGIN
        for wtext in line.split():
            width = max(len(wtext) * 6.0, 6.0)
            words.append(DownstreamWord(
                word_id=f"w{wid}",
                page=1,
                bbox=[round(x, 2), round(y, 2), round(x + width, 2), round(y + SYNTH_LINE_HEIGHT, 2)],
                text=wtext,
                source="text_layer",
                visible=True,
                flags=[],
                classification="VERIFIED",
                size=12.0,
                bold=False,
                color=0,
                font="Helvetica",
            ))
            x += width + 6.0
            wid += 1
        y += SYNTH_LINE_PITCH
    return words


def _flag_words(matched) -> list:
    """All text-layer words (incl. excluded ones) - used ONLY for S4 manipulation
    flags (M1/M4 need hidden/not-visible words); never for structure or skills."""
    return [w for w in matched if getattr(w, "flags", None)]


def _run_verifier(output, file_bytes, clean_text, downstream_words, ctx, matched, sanitized_artifact) -> Optional[dict]:
    """Independent verifier L1-L3 (Section 4.5), behind config.verifier_enabled.

    Never changes the output; result is appended to the single audit log.
    """
    if not config.verifier_enabled:
        return None
    try:
        from app.verifier import verify_all
        results = verify_all(
            output,
            file_bytes=file_bytes,
            clean_text=clean_text,
            word_records=downstream_words,
            track=getattr(ctx, "track", "resume"),
            uploaded_at=getattr(ctx, "uploaded_at", None),
            flag_records=_flag_words(matched),
            sanitized_bytes=(
                sanitized_artifact.sanitized_bytes
                if sanitized_artifact is not None and sanitized_artifact.cdr_applied
                else None
            ),
        )
        summary = {lvl: r.to_dict() for lvl, r in results.items()}
        append_log("VERIFIER_RESULT", {
            "report_hash": output.report_hash,
            "all_passed": all(r.passed for r in results.values()),
            "levels": summary,
        })
        return summary
    except Exception as exc:
        _log_db_error("verifier", exc)
        return None


def _non_pdf_verdict(file_type: str, clean_text: str, hidden_runs: list) -> Verdict:
    """ADR-041 A2: DOCX/TXT get the same injection scan + compute_verdict as
    PDF; hidden DOCX runs are findings and are injection-scanned too. Non-PDF
    parity still keeps them at REVIEW at least (no visual witness)."""
    from stages.s2_verify.rules_engine import scan_document_texts
    from stages.s2_verify.verdict_engine import compute_verdict
    flags = []
    for h in hidden_runs:
        flags.append((h["rule_id"], f"{h['part']}: excluded {h['rule_id'].lower()} run", h["severity"], 0))
    texts = [clean_text] + [h["text"] for h in hidden_runs]
    strong, weak = scan_document_texts(texts)
    v = compute_verdict(flags, strong, weak, config.weights)
    if v.status == "QUARANTINE" or file_type not in ("docx", "text"):
        return v
    return Verdict(
        status="REVIEW", score=v.score,
        rules=list(v.rules) + ["NON_PDF_PARITY"],
        reasons=list(v.reasons) + ["non_pdf_synthetic_provenance_review"],
        findings=list(v.findings),
    )


def _with_no_extractable_text(verdict: Verdict) -> Verdict:
    """ADR-041 A4: NO_EXTRACTABLE_TEXT (Medium) -> REVIEW; never CLEAN."""
    if "NO_EXTRACTABLE_TEXT" in verdict.rules:
        return verdict
    status = "REVIEW" if verdict.status == "CLEAN" else verdict.status
    reasons = list(verdict.reasons) + ["NO_EXTRACTABLE_TEXT: document has no clean text"]
    return Verdict(
        status=status, score=verdict.score, rules=list(verdict.rules) + ["NO_EXTRACTABLE_TEXT"],
        reasons=reasons,
        findings=list(verdict.findings) + [Finding(rule_id="NO_EXTRACTABLE_TEXT",
                                                   evidence="no clean text after verification", severity="Medium")],
    )


def _audit_filename(upload_id: str, sha256: str, ctx) -> None:
    """ADR-041 A1: the original filename lives ONLY in the audit payload."""
    orig = getattr(ctx, "original_filename", "") or ""
    if orig and orig != ctx.filename:
        try:
            append_log("GATE_DECISION", {
                "upload_id": upload_id, "sha256": sha256, "decision": "FILENAME_SANITISED",
                "original_filename": orig[:500], "filename": ctx.filename, "outcome": ctx.outcome,
            })
        except Exception as exc:
            _log_db_error("audit_filename", exc)


def _audit_cache_hit(upload_id: str, sha256: str, cached: Phase1Output) -> None:
    """Cache hits are audited: GATE_DECISION / CACHE_HIT with the cached tier."""
    try:
        tier = cached.file_state.risk_tier if cached.file_state else cached.verdict.status
        append_log("GATE_DECISION", {
            "upload_id": upload_id, "sha256": sha256, "decision": "CACHE_HIT",
            "tier": tier, "report_hash": cached.report_hash,
        })
    except Exception as exc:
        _log_db_error("audit_cache_hit", exc)


def _finish_batch(batch, out: Phase1Output, sha256: str) -> Phase1Output:
    """Flush the upload's log entries in ONE transaction (P3-19). If the audit
    log cannot be written the upload fails closed (FAILED output)."""
    try:
        flush_batch(batch)
        return out
    except Exception as exc:
        # ADR-046: fail CLOSED. If even the FAILED output cannot be sealed, the
        # original (possibly CLEAN) result must not be returned unaudited.
        return _sealed_failed(sha256, f"audit_log_unavailable: {exc}", dict(out.timings_ms or {}), dict(out.versions))


def _audit(upload_id: str, sha256: str, tier: str, rules: list, out: Phase1Output) -> None:
    """Single audit write for terminal outputs (same in sync and async paths)."""
    try:
        audit_insert(upload_id, sha256, tier, rules, str(out.model_dump()))
    except Exception as exc:
        _log_db_error("audit_insert", exc)


def _persist_blocked_scan(ctx, sha256: str) -> None:
    """Persist the scan_results row for BLOCKED uploads (raw pre-scan + scanner)."""
    if not ctx.scan_findings:
        return
    try:
        scan_result_insert_full(
            sha256=sha256,
            file_type=ctx.file_type,
            original_size=ctx.size_bytes,
            sanitized_size=0,
            scan_engine="raw+yara+cdr",
            infected=True,
            threat_name=ctx.reason,
            sanitized_sha256=(
                hashlib.sha256(ctx.sanitized_artifact.sanitized_bytes).hexdigest()
                if ctx.sanitized_artifact and ctx.sanitized_artifact.sanitized_bytes
                else None
            ),
            findings=[{
                "rule_id": f.rule_id,
                "stage": f.stage,
                "scan_layer": f.scan_layer,
                "severity": f.severity,
                "description": f.description,
                "matched_strings": f.matched_strings,
            } for f in ctx.scan_findings],
            cdr_applied=False,
            cdr_method=None,
        )
    except Exception as exc:
        _log_db_error("scan_result_insert_full", exc)


def _pre_gate_stop_output(upload_id: str, sha256: str, pre_result: dict, timings_ms: dict, versions: dict) -> Phase1Output:
    """P1-9: SUPERSEDED / ARCHIVED_INACTIVE are lifecycle states, not FAILED."""
    state = pre_result.get("state")
    if state not in ("SUPERSEDED", "ARCHIVED_INACTIVE"):
        out = _seal_early_exit(_failed_output(sha256, pre_result["reason"], timings_ms), versions)
        _audit(upload_id, sha256, "FAILED", ["PRE_GATE_STOP"], out)
        return out
    out = Phase1Output(
        sections=[], tokens=[],
        verdict=Verdict(status=state, score=0.0, rules=[state], reasons=[pre_result["reason"]]),
        versions=versions, timings_ms=timings_ms, prev_hash=sha256,
        report_hash="", signature="", raw_sha256=sha256,
    )
    _seal_early_exit(out, versions)
    _audit(upload_id, sha256, state, [state], out)
    return out


# Stage 4/5 signals that may lift the verdict (ADR-032: CLEAN -> REVIEW only,
# never QUARANTINE; formatting rules F1-F6 / layout rules weigh 0).
STRUCTURE_LIFT_RULES = ("R8_DATE_IN_FUTURE", "R9_END_BEFORE_START")


def _apply_structure_feed(verdict: Verdict, file_state, structure_result, skills,
                          upload_id: Optional[str] = None, sha256: Optional[str] = None):
    """P2 (behind structure_flags_feed_verdict, default off): feed Stage 4/5
    flags into the verdict. Additive findings; can only lift CLEAN -> REVIEW."""
    if not config.structure_flags_feed_verdict or structure_result is None:
        return verdict, file_state
    findings = list(verdict.findings)
    lift = False
    seen = {f.rule_id for f in findings}
    m_ids = sorted({
        (mf.flag_id if hasattr(mf, "flag_id") else mf.get("flag_id"))
        for mf in (structure_result.manipulation_flags or [])
    })
    for fid in m_ids:
        if fid and fid not in seen:
            findings.append(Finding(rule_id=fid, evidence="Stage 4 manipulation flag", severity="Low"))
            seen.add(fid)
            lift = True
    for rid in structure_result.rule_flags or []:
        if rid in STRUCTURE_LIFT_RULES and rid not in seen:
            findings.append(Finding(rule_id=rid, evidence="Stage 4 date integrity rule", severity="Low"))
            seen.add(rid)
            lift = True
    if any(t.get("negative_pair_blocked") for t in (skills or [])) and "S5_NEGATIVE_PAIR_BLOCKED" not in seen:
        findings.append(Finding(rule_id="S5_NEGATIVE_PAIR_BLOCKED",
                                evidence="Stage 5 blocked a fuzzy merge across a negative pair",
                                severity="Informational"))
    if len(findings) == len(verdict.findings):
        return verdict, file_state
    status = verdict.status
    reasons = list(verdict.reasons)
    lifted_rules = [f.rule_id for f in findings[len(verdict.findings):] if f.severity != "Informational"]
    if lift and status == "CLEAN":
        status = "REVIEW"
        reasons.append("structure_feed: Stage 4 flags lifted CLEAN -> REVIEW (ADR-032 cap)")
        append_log("STRUCTURE_FEED", {
            "upload_id": upload_id,
            "sha256": sha256,
            "from": "CLEAN",
            "to": "REVIEW",
            "rules": lifted_rules,
        })
    new_verdict = Verdict(
        status=status, score=verdict.score,
        rules=list(verdict.rules) + [f.rule_id for f in findings[len(verdict.findings):]],
        reasons=reasons, findings=findings,
    )
    if file_state is not None:
        file_state = file_state.model_copy(deep=True)
        file_state.findings = list(file_state.findings) + findings[len(verdict.findings):]
        if lift and file_state.risk_tier == "CLEAN":
            file_state.risk_tier = "REVIEW"
            file_state.parse_status = "REVIEW_HOLD"
    return new_verdict, file_state


def _failed_output(sha256: str, reason: str, timings_ms: dict) -> Phase1Output:
    """Programming errors and unexpected failures → FAILED, never QUARANTINE (Section 6.13, 11)."""
    verdict = Verdict(
        status="FAILED",
        score=10.0,
        rules=["PIPELINE_ERROR"],
        reasons=[reason],
    )
    return Phase1Output(
        sections=[],
        tokens=[],
        verdict=verdict,
        versions={"pipeline_version": config.pipeline_version, "rules_version": config.rules_version},
        timings_ms=timings_ms,
        prev_hash=sha256,
        report_hash="",
        signature="",
    )


def _seal_early_exit(out: Phase1Output, versions: dict) -> Phase1Output:
    """Canonical seal recipe for every early-exit output (ADR-038):
    report_hash = norm_hash(model_dump minus signature/report_hash/timings_ms),
    signature over the real file_state hash."""
    if seals_key_id(versions):  # pipeline_version >= 1.2.0: key id sealed (ADR-040)
        out.seal_key_id = signer_key_id()
    out.report_hash = norm_hash(out.model_dump(exclude={"signature", "report_hash", "timings_ms"}))
    fs_hash = state_hash(out.file_state.model_dump() if out.file_state else {})
    out.signature = seal_fields(out.report_hash, fs_hash, versions)
    return out


def _sealed_failed(sha256: str, reason: str, timings_ms: dict, versions: dict) -> Phase1Output:
    return _seal_early_exit(_failed_output(sha256, reason, timings_ms), versions)


def _close(doc) -> None:
    try:
        if doc is not None:
            doc.close()
    except Exception:
        pass


def _scan_findings_dicts(ctx) -> list:
    return [
        {
            "rule_id": f.rule_id,
            "stage": f.stage,
            "severity": f.severity,
            "description": f.description,
            "matched_strings": f.matched_strings,
        }
        for f in (ctx.scan_findings or [])
    ]


class _VerifyRequest:
    """Yielded by the engine when it needs Stage 2; the driver answers with the
    verify_pages 9-tuple (sync or async) or throws the Stage 2 exception."""
    __slots__ = ("doc", "sha256")

    def __init__(self, doc, sha256):
        self.doc = doc
        self.sha256 = sha256


def _phase1_engine(file_bytes: bytes, filename: str, upload_id: str, progress=None):
    """Single pipeline engine shared by run_phase1 and run_phase1_async (P2).

    Flow per Section 2: Stage 1 Upload -> Stage 3 pre-gate -> Stage 2 Verify ->
    Stage 3 post-gate -> Stage 4 Structure -> Stage 5 Normalise -> Sealer.
    Generator: yields one _VerifyRequest for Stage 2 (PDF only) and returns the
    Phase1Output. Only Stage 2 differs between sync and async, so the two entry
    points can no longer drift.
    """
    timings_ms: dict = {}
    versions = {
        "pipeline_version": config.pipeline_version,
        "rules_version": config.rules_version,
    }

    started: set = set()

    def _emit(stage: str, status: str, ms=None):
        """Real per-stage progress (ADR-039 P2-15); never breaks the pipeline."""
        if progress is None:
            return
        try:
            progress(stage, status, ms)
        except Exception:
            pass

    def start(stage: str) -> float:
        started.add(stage)
        _emit(stage, "running")
        return _now_ms()

    def record(stage: str, start: float):
        if stage not in started:
            started.add(stage)
            _emit(stage, "running")
        duration = round((_now_ms() - start), 2)
        timings_ms[stage] = duration
        record_stage(stage, "ok", duration)
        _emit(stage, "done", duration)

    # ---- Stage 1: Intake ----
    sha256 = original_sha256(file_bytes)
    t0 = start("stage1_intake")
    doc = None
    try:
        ctx = intake(file_bytes, filename, upload_id, config)
        record("stage1_intake", t0)
        _audit_filename(upload_id, sha256, ctx)

        if ctx.outcome == "DUPLICATE":
            # Cache hit: return stored result (Section 12.4), audited (ADR-039 P3-20)
            if ctx.cached_output is not None:
                try:
                    cached = Phase1Output.model_validate(ctx.cached_output)
                    _audit_cache_hit(upload_id, sha256, cached)
                    return cached
                except Exception as exc:
                    _log_db_error("cache_validate", exc)
            # Cache hit but cached output invalid
            out = _sealed_failed(sha256, "intake: cache_hit_invalid", timings_ms, versions)
            _audit(upload_id, sha256, "FAILED", ["CACHE_INVALID"], out)
            return out

        if ctx.outcome in ("REJECTED", "EXPIRED"):
            # REJECTED/EXPIRED -> QUARANTINE (sealed, reason preserved)
            out = Phase1Output(
                sections=[], tokens=[],
                verdict=Verdict(status="QUARANTINE", score=10.0, rules=[ctx.outcome], reasons=[ctx.reason],
                                findings=[Finding(rule_id=ctx.outcome, evidence=ctx.reason, severity="Medium")]),
                versions=versions, timings_ms=timings_ms, prev_hash=sha256,
                report_hash="", signature="",
            )
            _seal_early_exit(out, versions)
            _audit(upload_id, sha256, "QUARANTINE", [ctx.outcome], out)
            return out

        if ctx.outcome not in ("READY", "BLOCKED"):
            # FAILED -> FAILED (programming or validation error)
            out = _sealed_failed(sha256, f"intake: {ctx.reason}", timings_ms, versions)
            _audit(upload_id, sha256, out.verdict.status, [ctx.reason], out)
            return out

        doc = ctx.doc
        # Stage 1 already ran synchronous scan + CDR (Section 5.2).
        sanitized_artifact = ctx.sanitized_artifact

        # Security block (scanner-infected / raw pre-scan) -> QUARANTINE (not a bug)
        if ctx.outcome == "BLOCKED":
            out = Phase1Output(
                sections=[], tokens=[],
                verdict=Verdict(status="QUARANTINE", score=10.0, rules=["SCAN_INFECTED"], reasons=[ctx.reason],
                                findings=[Finding(rule_id=f.rule_id, evidence=f.description, severity=f.severity)
                                          for f in (ctx.scan_findings or [])]),
                versions=versions, timings_ms=timings_ms, prev_hash=sha256,
                report_hash="", signature="",
            )
            _persist_blocked_scan(ctx, sha256)
            _seal_early_exit(out, versions)
            _audit(upload_id, sha256, "QUARANTINE", ["SCAN_INFECTED"], out)
            _close(doc)
            return out

        # Conditional CDR: reopen from sanitized bytes when CDR was applied.
        if sanitized_artifact.cdr_applied and sanitized_artifact.sanitized_bytes:
            try:
                _close(doc)
                doc = pymupdf.open(stream=sanitized_artifact.sanitized_bytes, filetype="pdf")
            except Exception as exc:
                _log_db_error("cdr_reopen", exc)
    except Exception as exc:  # Stage1Error or programming error -> FAILED, never QUARANTINE
        record("stage1_intake", t0)
        if not isinstance(exc, Stage1Error):
            _log_db_error("stage1_intake", exc)
        out = _sealed_failed(sha256, f"intake: {exc}", timings_ms, versions)
        _audit(upload_id, sha256, "FAILED", ["PIPELINE_ERROR"], out)
        _close(doc)
        return out

    # ---- Stage 3 pre-gate (before Stage 2 verify) ----
    t0 = start("stage3_pre_gate")
    scan_findings_dicts = _scan_findings_dicts(ctx)
    # Stage 1 already read the result cache (READY = miss): read it once (P3-20)
    pre_result = govern_pre(upload_id, sha256, config, scan_findings_dicts,
                            version_seq=getattr(ctx, "version_seq", 0), skip_cache=True)
    record("stage3_pre_gate", t0)
    if pre_result.get("cached_output") is not None:
        try:
            out = Phase1Output.model_validate(pre_result["cached_output"])
            _close(doc)
            return out
        except Exception as exc:
            _log_db_error("cache_validate", exc)
    if not pre_result["proceed"]:
        out = _pre_gate_stop_output(upload_id, sha256, pre_result, timings_ms, versions)
        _close(doc)
        return out

    # ---- Stage 2: Verify (PDF) / non-PDF synthetic provenance ----
    flags: list = []
    _page_sizes = None
    _parse_status = None
    clean_artifact_sha256 = clean_hash([])
    if doc is None:
        # ADR-041 A2: DOCX -> visible paragraphs (hidden / white / tiny runs and
        # comments excluded + reported); TXT -> normalised UTF-8 text. Both run
        # the same injection scan + compute_verdict as PDF (strong -> QUARANTINE).
        hidden_runs: list = []
        if ctx.file_type == "docx" and file_bytes[:4] == b"PK\x03\x04":
            try:
                from stages.docx_text import extract_docx_text
                dt = extract_docx_text(file_bytes, config.tiny_font_max_pt)
                clean_text, hidden_runs = dt.text, dt.hidden
            except Exception as exc:
                _log_db_error("docx_text", exc)
                clean_text = ""
        else:
            clean_text = sanitized_artifact.sanitized_bytes.decode("utf-8", errors="replace") if sanitized_artifact.sanitized_bytes else ""
        matched: List = _synthetic_words(clean_text)
        ocr_only: List = []
        verdict = _non_pdf_verdict(ctx.file_type, clean_text, hidden_runs)
        _parse_status = "PARSED"
        block_hashes = [block_hash({"block_id": w.word_id, "page": w.page, "bbox": list(w.bbox),
                                    "verdict": w.classification or "UNCORROBORATED_NOT_VISIBLE"}) for w in matched]
        clean_artifact_sha256 = clean_hash(block_hashes) if block_hashes else clean_hash([])
        record("stage2_verify", t0)  # record timing even though skipped
    else:
        t0 = start("stage2_verify")
        try:
            result = yield _VerifyRequest(doc, sha256)
            (_page_reports, flags, matched, ocr_only, clean_text, verdict,
             _block_records, _parse_status, clean_artifact_sha256) = result
            _page_sizes = {p.number: (float(p.rect.width), float(p.rect.height)) for p in doc}
            record("stage2_verify", t0)
        except Exception as exc:
            record("stage2_verify", t0)
            _log_db_error("stage2_verify", exc)
            out = _sealed_failed(sha256, f"verify: {exc}", timings_ms, versions)
            _audit(upload_id, sha256, "FAILED", ["PIPELINE_ERROR"], out)
            _close(doc)
            return out

    # ADR-041 A4: a document without clean text is never CLEAN
    if not (clean_text or "").strip():
        verdict = _with_no_extractable_text(verdict)

    # ---- Stage 3 post-gate (after Stage 2) ----
    t0 = start("stage3_post_gate")
    file_state = None
    try:
        quarantine_payload = None
        if verdict.status == "QUARANTINE":
            quarantine_payload = json_dumps({"flags": flags, "verdict": verdict.model_dump()})
        post_result = govern_post(
            upload_id, sha256, verdict, quarantine_payload,
            scan_findings=scan_findings_dicts,
            cdr_applied=sanitized_artifact.cdr_applied if sanitized_artifact else False,
            clean_artifact_sha256=clean_artifact_sha256,
        )
        record("stage3_post_gate", t0)
        file_state = post_result.get("file_state")
        if not post_result["proceed"]:
            # QUARANTINE is a legitimate outcome (Section 11), not a bug
            out = Phase1Output(
                sections=[], tokens=[],
                verdict=Verdict(status="QUARANTINE", score=10.0, rules=list(verdict.rules),
                                reasons=[post_result["reason"]], findings=verdict.findings),
                file_state=file_state,
                versions=versions,
                timings_ms=timings_ms,
                prev_hash=sha256,
                report_hash="",
                signature="",
                clean_artifact_sha256=clean_artifact_sha256,
                raw_sha256=sha256,
                sanitized_sha256=sanitized_artifact.sha256 if sanitized_artifact else None,
                stage2_parse_status=_parse_status if seals_since(versions, (1, 3, 0)) else None,
            )
            _seal_early_exit(out, versions)
            _close(doc)
            return out
    except Exception as exc:
        record("stage3_post_gate", t0)
        _log_db_error("stage3_post_gate", exc)
        out = _sealed_failed(sha256, f"post_gate: {exc}", timings_ms, versions)
        _audit(upload_id, sha256, "FAILED", ["PIPELINE_ERROR"], out)
        _close(doc)
        return out

    # ---- Stage 4: Structure (clean_text words only) ----
    downstream_words = _clean_words(matched, ocr_only)
    _as_of_d = as_of_from_uploaded_at(ctx.uploaded_at)
    as_of_iso = _as_of_d.isoformat() if _as_of_d else None
    t0 = start("stage4_structure")
    try:
        structure_result = extract_structure(
            clean_text,
            downstream_words,
            track=ctx.track,
            uploaded_at=ctx.uploaded_at,
            flag_records=_flag_words(matched),
            as_of=as_of_iso,
            page_sizes=_page_sizes,
        )
        record("stage4_structure", t0)
    except Exception as exc:
        record("stage4_structure", t0)
        _log_db_error("stage4_structure", exc)
        # ADR-046: a Stage 4 crash is recorded, never just "no sections"
        structure_result = StructureResult(sections=[], fields=[], date_intervals=[], labels=[],
                                           rule_flags=["STRUCTURE_FAILED"],
                                           manipulation_flags=[], conservation_ledger=[], record_root="",
                                           pii_ref="", track=ctx.track, lines=[], proposer=None, content_tree=None)

    # ---- Stage 5: Normalise + Seal ----
    t0 = start("stage5_normalise")
    try:
        taxonomy = load_taxonomy()
        skills = normalise_tokens(
            skill_candidates(structure_result, downstream_words, taxonomy), taxonomy,
            track=ctx.track,
        )
        record("stage5_normalise", t0)

        # invariants live on the first skill; lift them to the top-level field
        unmapped_rate = None
        invariants = None
        if skills:
            invariants = skills[0].pop("_invariants", None)
            unmapped_rate = invariants.get("unmapped_rate") if invariants else None

        verdict, file_state = _apply_structure_feed(verdict, file_state, structure_result, skills,
                                                    upload_id=upload_id, sha256=sha256)
        output = build_output(
            sections=structure_result.sections,
            tokens=_word_records(downstream_words),
            verdict=verdict,
            file_state=file_state,
            versions=versions,
            timings_ms=timings_ms,
            prev_hash=sha256,
            structure_result=structure_result,
            clean_artifact_sha256=clean_artifact_sha256,
            raw_sha256=sha256,
            sanitized_sha256=sanitized_artifact.sha256 if sanitized_artifact else None,
            normalised_tokens=skills,
            taxonomy_version=taxonomy_version(),
            negative_pairs_applied=config.negative_pairs,
            unmapped_rate=unmapped_rate,
            invariants=invariants,
            as_of=as_of_iso,
            confidence_model=CONFIDENCE_MODEL if getattr(structure_result, "content_tree", None) else None,
            normalised_roles=raw_roles(structure_result),
            stage2_parse_status=_parse_status,
        )

        _run_verifier(output, file_bytes, clean_text, downstream_words, ctx, matched, sanitized_artifact)
        try:
            write_cache(sha256, output)
        except Exception as exc:
            _log_db_error("write_cache", exc)
        _close(doc)
        return output
    except Exception as exc:
        record("stage5_normalise", t0)
        _log_db_error("stage5_normalise", exc)
        out = _sealed_failed(sha256, f"normalise: {exc}", timings_ms, versions)
        _audit(upload_id, sha256, "FAILED", ["PIPELINE_ERROR"], out)
        _close(doc)
        return out


def run_phase1(file_bytes: bytes, filename: str, upload_id: str, progress=None) -> Phase1Output:
    """ENTRY: run_phase1(file_bytes, filename, upload_id) - sync driver."""
    gen = _phase1_engine(file_bytes, filename, upload_id, progress=progress)
    batch = LogBatch()
    with batching(batch):
        try:
            request = next(gen)
            while True:
                try:
                    result = verify_pages(request.doc, request.sha256, config)
                except Exception as exc:
                    request = gen.throw(exc)
                else:
                    request = gen.send(result)
        except StopIteration as stop:
            out = stop.value
    return _finish_batch(batch, out, original_sha256(file_bytes))


_ENGINE_DONE = object()


def _engine_step(gen, mode: str, value=None):
    """Run one engine step; returns the next request or (_ENGINE_DONE, output)."""
    try:
        if mode == "next":
            return next(gen)
        if mode == "send":
            return gen.send(value)
        return gen.throw(value)
    except StopIteration as stop:
        return (_ENGINE_DONE, stop.value)


async def run_phase1_async(file_bytes: bytes, filename: str, upload_id: str, process_pool=None, thread_pool=None,
                           progress=None) -> Phase1Output:
    """Async driver: same engine; only Stage 2 runs on the event loop
    (page-level concurrency). Every other engine step (intake, scanning, gates,
    Stages 4-5, sealing, DB writes) runs in a worker thread via
    asyncio.to_thread so the loop is never blocked. Steps are strictly
    sequential, so the pymupdf document is never used concurrently."""
    import asyncio

    gen = _phase1_engine(file_bytes, filename, upload_id, progress=progress)
    batch = LogBatch()

    def _step(*args):
        with batching(batch):  # worker-thread context: buffer this step's entries
            return _engine_step(*args)

    step = await asyncio.to_thread(_step, gen, "next")
    while not (isinstance(step, tuple) and step and step[0] is _ENGINE_DONE):
        request = step
        try:
            with batching(batch):
                result = await verify_pages_async(
                    request.doc, request.sha256, config,
                    process_pool=process_pool, thread_pool=thread_pool,
                )
        except Exception as exc:
            step = await asyncio.to_thread(_step, gen, "throw", exc)
        else:
            step = await asyncio.to_thread(_step, gen, "send", result)
    return await asyncio.to_thread(_finish_batch, batch, step[1], original_sha256(file_bytes))
