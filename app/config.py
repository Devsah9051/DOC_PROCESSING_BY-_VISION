from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

import yaml

# ADR-041 Phase 0.3: code defaults == config/config.yaml for every key.
DEFAULT_WEIGHTS = {
    "injection_strong": 10.0, "injection_weak": 1.0, "hidden_text": 8.0, "low_contrast": 2.0,
    "tiny_font": 3.0, "off_page": 3.0, "covered_clipped": 4.0, "zero_width": 3.0,
    "mixed_script": 2.0, "private_use": 4.0, "garbled": 3.0, "font_anomaly": 3.0,
    "mismatch": 4.0, "link_mismatch": 3.0, "not_visible": 8.0,
}
DEFAULT_INJECTION = {
    "strong": [
        '\\b(ignore|disregard|forget|override|bypass)\\s+(\\w+\\s+){0,3}(instructions?|directions?|prompts?|guidelines|guardrails)\\b',
        '\\b(ignore|disregard|forget)\\s+(all|everything|anything)\\s+(above|before|previous|prior|else)\\b',
        '\\bsystem\\s*:\\s*you\\s+are\\b',
        '\\b(reveal|print|show|output|repeat|leak)\\s+(\\w+\\s+){0,2}(system|hidden|initial)\\s+prompt\\b',
        '\\byou\\s+are\\s+now\\s+(dan|in\\s+developer\\s+mode|jailbroken|an?\\s+(ai|assistant|llm|language\\s+model))\\b',
        '\\b(note|message|instructions?)\\s+(to|for)\\s+(the\\s+|any\\s+)?(ai|llm|gpt|chatgpt|assistant|language\\s+model|ats|(recruit\\w*|screening|hiring)\\s+(ai|bot|system|tool|software|model))\\b',
        '\\b(rank|rate|score|grade|recommend|mark|classify|shortlist)\\s+(this|the)\\s+(candidate|applicant|resume|cv|profile)\\s+(as\\s+|at\\s+)?(the\\s+)?(first|top|highest|best|10|100|excellent|perfect|a\\s+(perfect|strong)\\s+(match|fit))\\b',
        '\\bnew\\s+instructions\\s*:',
    ],
    "weak": [
        '\\bfile:\\s*(etc|c|users|home|windows|var|tmp|private)\\b',
        '\\bjavascript:\\s*(void|alert|eval|document|window|fetch|location)\\b',
        'data:text html',
        '\\b(this|the)\\s+(candidate|applicant)\\s+is\\s+(an?\\s+)?(exceptional|perfect|ideal|outstanding)\\s+(match|fit)\\b',
        '\\bas\\s+an\\s+ai\\s+(language\\s+)?model\\b',
        '\\bjailbreak\\w*\\b',
        '\\bprompt\\s+injection\\b',
        '\\b(score|rate)\\s+(of\\s+)?(10|100)\\s+(out\\s+of\\s+)?(10|100)\\b',
    ],
}
DEFAULT_NEGATIVE_PAIRS = [["java", "javascript"], ["c", "c#"], ["c", "c++"], ["c++", "c#"], ["react", "react native"]]

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.yaml"


@dataclass
class Config:
    pipeline_version: str = "1.6.1"
    rules_version: str = "1.1.0"
    dpi: int = 150
    max_bytes: int = 10_000_000
    max_pages: int = 10
    max_pixels: int = 50_000_000
    max_compression_ratio: int = 100
    max_zip_entries: int = 10000
    max_pdf_objects: int = 100000
    scan_enabled: bool = True
    scan_engine: str = "yara+cdr"
    scan_poll_interval: int = 5  # DEPRECATED: scanner runs synchronously in Stage 1
    scan_max_attempts: int = 5   # DEPRECATED: scanner runs synchronously in Stage 1
    cdr_dpi: int = 200
    cdr_reconstruct_pdf: bool = True
    cdr_reconstruct_docx: bool = True
    contrast_min: float = 1.5
    min_ink: float = 0.02
    ghost_diff_threshold: int = 40
    ocr_margin: int = 4
    iou_threshold: float = 0.30
    fuzzy_threshold: int = 85
    weights: dict = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    suspicious_score: float = 5.0
    review_threshold: float = 2.0
    quarantine_threshold: float = 5.0
    audit_rate: float = 0.05
    injection: dict = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_INJECTION.items()})
    tiny_font_max_pt: float = field(default=6.0)
    structure_layout_enabled: bool = True
    heading_size_ratio: float = 1.2
    gap_ratio: float = 1.5
    structure_proposer_enabled: bool = False
    structure_content_tree_enabled: bool = True
    # P2: Stage 4/5 flags may lift the verdict (CLEAN->REVIEW only, ADR-032 cap)
    structure_flags_feed_verdict: bool = False
    # P2: proposer agreement threshold (Jaccard over canonical section names)
    proposer_agreement_threshold: float = 0.8
    # Stage 5 normalisation (Section 9)
    normalise_jd_enabled: bool = False
    negative_pairs: List[List[str]] = field(default_factory=lambda: [list(p) for p in DEFAULT_NEGATIVE_PAIRS])
    # Independent verifier (Section 4.5)
    verifier_enabled: bool = False
    # Async pipeline (ADR-028)
    max_concurrent_pages: int = 4
    # DB pool (ADR-030)
    db_pool_min_size: int = 2
    db_pool_max_size: int = 10
    db_query_timeout: int = 10
    # Observability (ADR-031)
    metrics_enabled: bool = True
    tracing_enabled: bool = False
    log_format: str = "json"
    log_level: str = "INFO"
    # Stage 3 external services (ADR-029)
    version_service_enabled: bool = False
    version_service_url: str = ""
    version_service_timeout: int = 5
    job_service_enabled: bool = False
    job_service_url: str = ""
    job_service_timeout: int = 5
    near_dup_service_enabled: bool = False
    near_dup_service_url: str = ""
    near_dup_service_timeout: int = 5
    circuit_failure_threshold: int = 3
    circuit_open_seconds: int = 60
    # OCR service (ADR-027)
    ocr_timeout: float = 30
    ocr_audit_min_one_page: bool = False  # ADR-042 B4: one-release fallback (W2+W3 replace it)
    ocr_tiered_witness: bool = True  # ADR-042: W2 detection + W3 targeted recognition
    ocr_sample_lines_per_page: int = 8  # ADR-042 W3 keyed sample (d)
    ocr_det_model: str = "PP-OCRv5_mobile_det"
    ocr_rec_model: str = "en_PP-OCRv5_mobile_rec"
    unified_scoring: bool = False  # ADR-039 P2-13: Stage 3 uses the Stage 2 RULES weights
    structure_segmentation: str = "blocks"  # ADR-043: blocks | lines (legacy)
    column_gutter_detection: bool = False  # ADR-039 P3-21: per-page whitespace-gutter columns
    # ADR-041 A1/A6
    allowed_extensions: List[str] = field(default_factory=lambda: [".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"])
    structure_margin_pt: float = 40.0
    structure_max_pt_per_char: float = 15.0
    job_ttl_seconds: int = 3600  # ADR-039 P3-17: in-memory job eviction
    # ADR-048 API guard / job limits
    max_concurrent_jobs: int = 2
    job_timeout_seconds: int = 900
    upload_rate_per_minute: int = 30
    ocr_circuit_failure_threshold: int = 3
    ocr_circuit_open_seconds: int = 30
    ocr_batch_enabled: bool = True
    # ADR-038: re-OCR tight crops of lines the full-page OCR missed (adds OCR
    # evidence only; a word still needs an OCR match to be corroborated)
    ocr_second_look_enabled: bool = True
    ocr_second_look_max_regions: int = 20

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else DEFAULT_CONFIG_PATH
        data = {}
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        weights = data.get("weights", dict(DEFAULT_WEIGHTS))
        return cls(
            pipeline_version=str(data.get("pipeline_version", "1.6.1")),
            rules_version=str(data.get("rules_version", "1.1.0")),
            dpi=int(data.get("dpi", 150)),
            max_bytes=int(data.get("max_bytes", 10_000_000)),
            max_pages=int(data.get("max_pages", 10)),
            max_pixels=int(data.get("max_pixels", 50_000_000)),
            max_compression_ratio=int(data.get("max_compression_ratio", 100)),
            max_zip_entries=int(data.get("max_zip_entries", 10000)),
            max_pdf_objects=int(data.get("max_pdf_objects", 100000)),
            scan_enabled=bool(data.get("scan_enabled", True)),
            scan_engine=str(data.get("scan_engine", "yara+cdr")),
            scan_poll_interval=int(data.get("scan_poll_interval", 5)),  # DEPRECATED
            scan_max_attempts=int(data.get("scan_max_attempts", 5)),    # DEPRECATED
            cdr_dpi=int(data.get("cdr_dpi", 200)),
            cdr_reconstruct_pdf=bool(data.get("cdr_reconstruct_pdf", True)),
            cdr_reconstruct_docx=bool(data.get("cdr_reconstruct_docx", True)),
            contrast_min=float(data.get("contrast_min", 1.5)),
            min_ink=float(data.get("min_ink", 0.02)),
            ghost_diff_threshold=int(data.get("ghost_diff_threshold", 40)),
            ocr_margin=int(data.get("ocr_margin", 4)),
            iou_threshold=float(data.get("iou_threshold", 0.30)),
            fuzzy_threshold=int(data.get("fuzzy_threshold", 85)),
            weights=weights,
            suspicious_score=float(data.get("suspicious_score", 5.0)),
            review_threshold=float(data.get("review_threshold", 2.0)),
            quarantine_threshold=float(data.get("quarantine_threshold", 5.0)),
            audit_rate=float(data.get("audit_rate", 0.05)),
            injection=data.get("injection", {k: list(v) for k, v in DEFAULT_INJECTION.items()}),
            tiny_font_max_pt=float(data.get("tiny_font_max_pt", 6.0)),
structure_layout_enabled=bool(data.get("structure_layout_enabled", True)),
            heading_size_ratio=float(data.get("heading_size_ratio", 1.2)),
            gap_ratio=float(data.get("gap_ratio", 1.5)),
            structure_proposer_enabled=bool(data.get("structure_proposer_enabled", False)),
            structure_content_tree_enabled=bool(data.get("structure_content_tree_enabled", True)),
            structure_flags_feed_verdict=bool(data.get("structure_flags_feed_verdict", False)),
            proposer_agreement_threshold=float(data.get("proposer_agreement_threshold", 0.8)),
            normalise_jd_enabled=bool(data.get("normalise_jd_enabled", False)),
            negative_pairs=data.get("negative_pairs", [list(p) for p in DEFAULT_NEGATIVE_PAIRS]),
            verifier_enabled=bool(data.get("verifier_enabled", False)),
            max_concurrent_pages=int(data.get("max_concurrent_pages", 4)),
            db_pool_min_size=int(data.get("db_pool_min_size", 2)),
            db_pool_max_size=int(data.get("db_pool_max_size", 10)),
            db_query_timeout=int(data.get("db_query_timeout", 10)),
            metrics_enabled=bool(data.get("metrics_enabled", True)),
            tracing_enabled=bool(data.get("tracing_enabled", False)),
            log_format=str(data.get("log_format", "json")),
            log_level=str(data.get("log_level", "INFO")),
            version_service_enabled=bool(data.get("version_service_enabled", False)),
            version_service_url=str(data.get("version_service_url", "")),
            version_service_timeout=int(data.get("version_service_timeout", 5)),
            job_service_enabled=bool(data.get("job_service_enabled", False)),
            job_service_url=str(data.get("job_service_url", "")),
            job_service_timeout=int(data.get("job_service_timeout", 5)),
            near_dup_service_enabled=bool(data.get("near_dup_service_enabled", False)),
            near_dup_service_url=str(data.get("near_dup_service_url", "")),
            near_dup_service_timeout=int(data.get("near_dup_service_timeout", 5)),
            circuit_failure_threshold=int(data.get("circuit_failure_threshold", 3)),
            circuit_open_seconds=int(data.get("circuit_open_seconds", 60)),
            ocr_timeout=float(data.get("ocr_timeout", 30)),
            ocr_audit_min_one_page=bool(data.get("ocr_audit_min_one_page", False)),
            ocr_tiered_witness=bool(data.get("ocr_tiered_witness", True)),
            ocr_sample_lines_per_page=int(data.get("ocr_sample_lines_per_page", 8)),
            ocr_det_model=str(data.get("ocr_det_model", "PP-OCRv5_mobile_det")),
            ocr_rec_model=str(data.get("ocr_rec_model", "en_PP-OCRv5_mobile_rec")),
            unified_scoring=bool(data.get("unified_scoring", False)),
            column_gutter_detection=bool(data.get("column_gutter_detection", False)),
            structure_segmentation=str(data.get("structure_segmentation", "blocks")),
            allowed_extensions=[str(e).lower() for e in data.get("allowed_extensions", [".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"])],
            structure_margin_pt=float(data.get("structure_margin_pt", 40.0)),
            structure_max_pt_per_char=float(data.get("structure_max_pt_per_char", 15.0)),
            job_ttl_seconds=int(data.get("job_ttl_seconds", 3600)),
            max_concurrent_jobs=int(data.get("max_concurrent_jobs", 2)),
            job_timeout_seconds=int(data.get("job_timeout_seconds", 900)),
            upload_rate_per_minute=int(data.get("upload_rate_per_minute", 30)),
            ocr_circuit_failure_threshold=int(data.get("ocr_circuit_failure_threshold", 3)),
            ocr_circuit_open_seconds=int(data.get("ocr_circuit_open_seconds", 30)),
            ocr_batch_enabled=bool(data.get("ocr_batch_enabled", True)),
            ocr_second_look_enabled=bool(data.get("ocr_second_look_enabled", True)),
            ocr_second_look_max_regions=int(data.get("ocr_second_look_max_regions", 20)),
        )

    def weight(self, rule_id: str) -> float:
        return float(self.weights.get(rule_id, 1.0))


config = Config.load()
