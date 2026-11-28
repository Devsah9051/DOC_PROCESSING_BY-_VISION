from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from concurrent.futures import ProcessPoolExecutor
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import config
from app.db import create_pool
from app.jobs import job_manager
from app.log import get_log_chain, verify_chain
from app.pipeline import run_phase1

_executor: ProcessPoolExecutor | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _executor
    create_pool()
    _executor = ProcessPoolExecutor(max_workers=2)
    yield
    if _executor:
        _executor.shutdown(wait=True)


app = FastAPI(title="EGCA Phase 1", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok", "pipeline_version": config.pipeline_version}


@app.post("/phase1")
async def phase1(upload_id: str = Form(...), file: UploadFile = File(...)):
    file_bytes = await file.read()
    filename = file.filename or "upload.pdf"
    loop = asyncio.get_event_loop()
    output = await loop.run_in_executor(_executor, run_phase1, file_bytes, filename, upload_id)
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

    job = job_manager.create_job(filename, file.content_type or "application/octet-stream", len(file_bytes), file_bytes)
    asyncio.create_task(job_manager.run_pipeline(job, file_bytes, filename, upload_id))
    return JSONResponse(content={"job_id": job.job_id, "upload_id": upload_id, "status": "pending"})


@app.get("/jobs/{job_id}/events")
async def job_events(job_id: str):
    """SSE stream of per-sub-task events for a job."""
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return StreamingResponse(
        job_manager.event_stream(job),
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
    job = job_manager.get_job(job_id)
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
