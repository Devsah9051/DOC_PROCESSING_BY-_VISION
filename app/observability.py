from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from contextvars import ContextVar
from typing import Optional

from app.config import config

_correlation_id: ContextVar[Optional[str]] = ContextVar("correlation_id", default=None)


def get_correlation_id() -> str:
    cid = _correlation_id.get()
    if cid is None:
        cid = uuid.uuid4().hex[:12]
        _correlation_id.set(cid)
    return cid


def set_correlation_id(cid: str) -> None:
    _correlation_id.set(cid)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": get_correlation_id(),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging() -> None:
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if config.log_format == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


_metrics_enabled = config.metrics_enabled

if _metrics_enabled:
    try:
        from prometheus_client import Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST

        PIPELINE_COUNTER = Counter("egca_pipeline_total", "Total pipeline runs", ["stage", "status"])
        STAGE_DURATION = Histogram("egca_stage_duration_seconds", "Stage duration", ["stage"])
        DB_QUERY_COUNTER = Counter("egca_db_query_total", "DB queries", ["operation"])
        DB_DURATION = Histogram("egca_db_query_duration_seconds", "DB query duration", ["operation"])
        OCR_COUNTER = Counter("egca_ocr_total", "OCR calls", ["result"])
        CIRCUIT_GAUGE = Gauge("egca_circuit_state", "Circuit state (1=open, 0=closed)", ["circuit"])
    except ImportError:
        _metrics_enabled = False


def record_stage(stage: str, status: str, duration_ms: float) -> None:
    if not _metrics_enabled:
        return
    try:
        PIPELINE_COUNTER.labels(stage=stage, status=status).inc()
        STAGE_DURATION.labels(stage=stage).observe(duration_ms / 1000.0)
    except Exception:
        pass


def record_db_query(operation: str, duration_ms: float) -> None:
    if not _metrics_enabled:
        return
    try:
        DB_QUERY_COUNTER.labels(operation=operation).inc()
        DB_DURATION.labels(operation=operation).observe(duration_ms / 1000.0)
    except Exception:
        pass


def record_ocr(result: str) -> None:
    if not _metrics_enabled:
        return
    try:
        OCR_COUNTER.labels(result=result).inc()
    except Exception:
        pass


def record_circuit_state(circuit_name: str, is_open: bool) -> None:
    if not _metrics_enabled:
        return
    try:
        CIRCUIT_GAUGE.labels(circuit=circuit_name).set(1 if is_open else 0)
    except Exception:
        pass


def metrics_response() -> tuple[bytes, str]:
    if not _metrics_enabled:
        return (b"# metrics disabled\n", "text/plain")
    try:
        return (generate_latest(), CONTENT_TYPE_LATEST)
    except Exception:
        return (b"# metrics error\n", "text/plain")


_tracer = None

if config.tracing_enabled:
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

        provider = TracerProvider()
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
        _tracer = trace.get_tracer("egca")
    except ImportError:
        pass


def trace_stage(stage: str):
    """Context manager for tracing a stage."""
    if _tracer is not None:
        return _tracer.start_as_current_span(stage)
    from contextlib import nullcontext
    return nullcontext()