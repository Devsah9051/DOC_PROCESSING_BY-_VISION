from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.config import config
from app.db import create_pool, pool
from app.jobs import get_job_manager
from app.log import get_log_chain, verify_chain
from app.observability import setup_logging, metrics_response, get_correlation_id, set_correlation_id
from app.circuit_breaker import all_breakers
from app.pipeline import run_phase1, run_phase1_async
from app.security import client_key, mask_audit, require_api_key, upload_limiter, validate_upload_id

# ADR-039 P2-9: no ProcessPoolExecutor - benchmark (scripts/benchmark_process_pool.py)
# showed ghost diff + contrast at ~20 ms/page inline; a process pool is slower
# (image pickling). process_pool stays None for API compatibility.
_executor = None
_OCR_WARMUP_ERROR: str | None = None  # ADR-041 A6
_thread_pool: ThreadPoolExecutor | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _executor, _thread_pool
    setup_logging()
    create_pool()
    _thread_pool = ThreadPoolExecutor(max_workers=config.max_concurrent_pages)
    # Initialize job manager with executors
    get_job_manager(process_pool=_executor, thread_pool=_thread_pool)
    global _OCR_WARMUP_ERROR
    try:
        from stages.s2_verify.ocr_service import get_ocr_service
        get_ocr_service().warm_up()
        _OCR_WARMUP_ERROR = None
    except Exception as exc:
        # ADR-041 A6: never silent - logged, and /health reports "degraded"
        _OCR_WARMUP_ERROR = f"{type(exc).__name__}: {exc}"[:300]
        import logging
        logging.getLogger("egca").error("OCR warm-up failed: %s", _OCR_WARMUP_ERROR)
    yield
    if _thread_pool:
        _thread_pool.shutdown(wait=True)


app = FastAPI(title="EGCA Phase 1", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:5174", "http://127.0.0.1:5174"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


UPLOAD_CHUNK = 1024 * 1024


async def read_capped(file: UploadFile, max_bytes: int) -> bytes:
    """ADR-039 P3-16: stream the upload in chunks; 413 as soon as it exceeds
    max_bytes, before the whole body is buffered."""
    buf = bytearray()
    while True:
        chunk = await file.read(UPLOAD_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(status_code=413, detail=f"file exceeds max_bytes={max_bytes}")
    return bytes(buf)


def _db_ping() -> None:
    # Use a short timeout so health checks don't block when DB is unavailable or slow
    with pool().connection(timeout=1.0) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()


@app.get("/health")
async def health():
    deps = {}
    try:
        await asyncio.to_thread(_db_ping)  # never blocks the event loop (P3-18)
        deps["db"] = "ok"
    except Exception as e:
        deps["db"] = f"error: {e}"
    try:
        from stages.s2_verify.ocr_service import get_ocr_service
        deps["ocr"] = get_ocr_service().health_check()
    except Exception as e:
        deps["ocr"] = f"error: {e}"
    deps["circuits"] = {b.status()["name"]: b.status()["state"] for b in all_breakers()}
    ocr = deps.get("ocr") if isinstance(deps.get("ocr"), dict) else {}
    if _OCR_WARMUP_ERROR:
        deps["ocr_warmup_error"] = _OCR_WARMUP_ERROR
    degraded = deps["db"] != "ok" or bool(_OCR_WARMUP_ERROR) or not ocr.get("model_loaded")
    return {
        "status": "degraded" if degraded else "ok",
        "pipeline_version": config.pipeline_version,
        "correlation_id": get_correlation_id(),
        "dependencies": deps,
    }


@app.get("/metrics")
async def metrics():
    data, content_type = metrics_response()
    return Response(content=data, media_type=content_type)


@app.post("/phase1", dependencies=[Depends(require_api_key)])
async def phase1(request: Request, upload_id: str = Form(...), file: UploadFile = File(...)):
    upload_id = validate_upload_id(upload_id) or upload_id
    upload_limiter.check(client_key(request), int(getattr(config, "upload_rate_per_minute", 30)))
    cid = get_correlation_id()
    set_correlation_id(cid)
    file_bytes = await read_capped(file, config.max_bytes)
    filename = file.filename or "upload.pdf"
    output = await run_phase1_async(
        file_bytes, filename, upload_id,
        process_pool=_executor, thread_pool=_thread_pool,
    )
    return JSONResponse(content=output.model_dump())


@app.post("/upload", dependencies=[Depends(require_api_key)])
async def upload(request: Request, upload_id: Optional[str] = Form(None), file: UploadFile = File(...)):
    """Accept a file, create a processing job, run the pipeline in the background,
    and return a job id for SSE polling."""
    upload_id = validate_upload_id(upload_id)
    upload_limiter.check(client_key(request), int(getattr(config, "upload_rate_per_minute", 30)))
    file_bytes = await read_capped(file, config.max_bytes)
    filename = file.filename or "upload.pdf"
    if not upload_id:
        import uuid

        upload_id = str(uuid.uuid4())

    job = get_job_manager().create_job(filename, file.content_type or "application/octet-stream", len(file_bytes), file_bytes)
    get_job_manager().start(job, file_bytes, filename, upload_id)  # strong task reference (P3-17)
    return JSONResponse(content={"job_id": job.job_id, "upload_id": upload_id, "status": "pending"})


@app.get("/jobs/{job_id}/events", dependencies=[Depends(require_api_key)])
async def job_events(job_id: str):
    """SSE stream of per-sub-task events for a job."""
    job = get_job_manager().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return StreamingResponse(
        get_job_manager().event_stream(job),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/jobs/{job_id}/result", dependencies=[Depends(require_api_key)])
async def job_result(job_id: str):
    """Return the final Phase1Output for a completed job."""
    job = get_job_manager().get_job(job_id)
    if not job:
        # evicted or before a restart: read the persisted result (P3-17)
        import json
        from app.db import job_result_get
        try:
            row = await asyncio.to_thread(job_result_get, job_id)
        except Exception:
            row = None
        if not row:
            raise HTTPException(status_code=404, detail="job not found")
        status, output_json = row
        payload = json.loads(output_json) if output_json else {}
        if status == "error":
            return JSONResponse(content={"status": "error", "error": payload.get("error")}, status_code=500)
        return JSONResponse(content=payload)
    if job.status == "error":
        return JSONResponse(content={"status": "error", "error": job.error}, status_code=500)
    if job.status != "complete" or job.result is None:
        return JSONResponse(content={"status": job.status}, status_code=202)
    return JSONResponse(content=job.result)


@app.get("/jobs/{job_id}/pages", dependencies=[Depends(require_api_key)])
async def job_pages(job_id: str):
    """ADR-047: page sizes (pt) of the in-memory previews of a finished job."""
    job = get_job_manager().get_job(job_id)
    if not job or not job.previews:
        raise HTTPException(status_code=404, detail="no preview")
    return JSONResponse(content={"pages": [{k: v for k, v in p.items() if k != "png"} for p in job.previews]})


@app.get("/jobs/{job_id}/pages/{page}.png", dependencies=[Depends(require_api_key)])
async def job_page_png(job_id: str, page: int):
    job = get_job_manager().get_job(job_id)
    if not job or not job.previews or not (0 <= page < len(job.previews)):
        raise HTTPException(status_code=404, detail="no preview")
    from fastapi.responses import Response
    return Response(content=job.previews[page]["png"], media_type="image/png",
                    headers={"Cache-Control": "private, max-age=600"})


@app.get("/audit/log", dependencies=[Depends(require_api_key)])
async def audit_log():
    """Return the append-only audit log chain (newest first) plus chain-verified status."""
    try:
        chain = await asyncio.to_thread(verify_chain)  # off the event loop (P3-18)
    except Exception:
        chain = False
    try:
        entries = await asyncio.to_thread(get_log_chain, 100)
    except Exception:
        entries = []
    # ADR-048: original file names are personal data - masked in the response
    return JSONResponse(content={"chain_verified": chain, "entries": mask_audit(entries)})