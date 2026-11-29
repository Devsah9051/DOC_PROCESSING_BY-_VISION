from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.config import config
from app.db import create_pool, pool
from app.jobs import get_job_manager
from app.log import get_log_chain, verify_chain
from app.observability import setup_logging, metrics_response, get_correlation_id, set_correlation_id
from app.circuit_breaker import all_breakers
from app.pipeline import run_phase1, run_phase1_async

_executor: ProcessPoolExecutor | None = None
_thread_pool: ThreadPoolExecutor | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _executor, _thread_pool
    setup_logging()
    create_pool()
    _executor = ProcessPoolExecutor(max_workers=config.max_concurrent_pages)
    _thread_pool = ThreadPoolExecutor(max_workers=config.max_concurrent_pages)
    # Initialize job manager with executors
    get_job_manager(process_pool=_executor, thread_pool=_thread_pool)
    try:
        from stages.s2_verify.ocr_service import get_ocr_service
        get_ocr_service().warm_up()
    except Exception:
        pass
    yield
    if _executor:
        _executor.shutdown(wait=True)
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


@app.get("/health")
async def health():
    deps = {}
    try:
        # Use a short timeout so health checks don't block when DB is unavailable or slow
        with pool().connection(timeout=1.0) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        deps["db"] = "ok"
    except Exception as e:
        deps["db"] = f"error: {e}"
    try:
        from stages.s2_verify.ocr_service import get_ocr_service
        deps["ocr"] = get_ocr_service().health_check()
    except Exception as e:
        deps["ocr"] = f"error: {e}"
    deps["circuits"] = {b.status()["name"]: b.status()["state"] for b in all_breakers()}
    return {
        "status": "ok",
        "pipeline_version": config.pipeline_version,
        "correlation_id": get_correlation_id(),
        "dependencies": deps,
    }


@app.get("/metrics")
async def metrics():
    data, content_type = metrics_response()
    return Response(content=data, media_type=content_type)


@app.post("/phase1")
async def phase1(upload_id: str = Form(...), file: UploadFile = File(...)):
    cid = get_correlation_id()
    set_correlation_id(cid)
    file_bytes = await file.read()
    filename = file.filename or "upload.pdf"
    output = await run_phase1_async(
        file_bytes, filename, upload_id,
        process_pool=_executor, thread_pool=_thread_pool,
    )
    return JSONResponse(content=output.model_dump())


@app.post("/upload")
async def upload(upload_id: Optional[str] = Form(None), file: UploadFile = File(...)):
    """Accept a file, create a processing job, run the pipeline in the background,
    and return a job id for SSE polling."""
    file_bytes = await file.read()
    filename = file.filename or "upload.pdf"
    if not upload_id:
        import uuid

        upload_id = str(uuid.uuid4())

    job = get_job_manager().create_job(filename, file.content_type or "application/octet-stream", len(file_bytes), file_bytes)
    asyncio.create_task(get_job_manager().run_pipeline(job, file_bytes, filename, upload_id))
    return JSONResponse(content={"job_id": job.job_id, "upload_id": upload_id, "status": "pending"})


@app.get("/jobs/{job_id}/events")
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


@app.get("/jobs/{job_id}/result")
async def job_result(job_id: str):
    """Return the final Phase1Output for a completed job."""
    job = get_job_manager().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status == "error":
        return JSONResponse(content={"status": "error", "error": job.error}, status_code=500)
    if job.status != "complete" or job.result is None:
        return JSONResponse(content={"status": job.status}, status_code=202)
    return JSONResponse(content=job.result)


@app.get("/audit/log")
async def audit_log():
    """Return the append-only audit log chain (newest first) plus chain-verified status."""
    try:
        chain = verify_chain()
    except Exception:
        chain = False
    try:
        entries = get_log_chain(100)
    except Exception:
        entries = []
    return JSONResponse(content={"chain_verified": chain, "entries": entries})