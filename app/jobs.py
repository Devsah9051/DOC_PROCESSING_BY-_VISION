from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Optional

from app.config import config
from app.pipeline import run_phase1_async


@dataclass
class SubTaskEvent:
    job_id: str
    stage: str
    task: str
    status: str  # pending | running | done | failed | skipped
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    ms: Optional[float] = None
    output: Optional[dict] = None

    def to_sse(self) -> str:
        import json

        payload = {
            "job_id": self.job_id,
            "stage": self.stage,
            "task": self.task,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "ms": self.ms,
            "output": self.output,
        }
        return f"data: {json.dumps(payload)}\n\n"


@dataclass
class Job:
    job_id: str
    filename: str
    content_type: str
    size: int
    sha256: str
    status: str = "pending"  # pending | processing | complete | error
    result: Optional[dict] = None
    error: Optional[str] = None
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    upload_id: Optional[str] = None


# Stage -> sub-task keys (drive the stepper exactly per spec)
STAGE_SUBTASKS: dict[str, list[str]] = {
    "intake": [
        "file_type",
        "size_check",
        "safe_filename",
        "sha256",
        "cache_check",
        "malware_scan",
        "version_register",
    ],
    "verify": [
        "text_extract",
        "cheap_rules",
        "font_rules",
        "render_ghost",
        "contrast",
        "ocr_gate",
        "match_ocr",
        "injection_scan",
        "verdict",
    ],
    "govern": ["pre_gate", "suspicion", "file_state", "audit_write"],
    "structure": [
        "sections",
        "fields",
        "date_intervals",
        "labels",
        "rule_flags",
        "manipulation_flags",
        "conservation_ledger",
        "record_root",
    ],
    "normalise": [
        "canonicalise",
        "provenance_status",
        "relations",
        "invariants",
        "report_hash",
        "seal",
        "cache_write",
    ],
}

# Per-stage output extraction: map (stage, task) -> result key(s)
STAGE_OUTPUT_KEYS: dict[str, dict[str, str]] = {
    "intake": {
        "file_type": "file_type",
        "size_check": "size_bytes",
        "safe_filename": "filename",
        "sha256": "sha256",
        "cache_check": "cache_hit",
        "malware_scan": "sanitized_artifact",
        "version_register": "version_id",
    },
    "verify": {
        "text_extract": "tokens",
        "cheap_rules": "verdict",
        "font_rules": "verdict",
        "render_ghost": "verdict",
        "contrast": "verdict",
        "ocr_gate": "verdict",
        "match_ocr": "verdict",
        "injection_scan": "verdict",
        "verdict": "verdict",
    },
    "govern": {
        "pre_gate": "verdict",
        "suspicion": "file_state",
        "file_state": "file_state",
        "audit_write": "file_state",
    },
    "structure": {
        "sections": "sections",
        "fields": "fields",
        "date_intervals": "date_intervals",
        "labels": "structure_labels",
        "rule_flags": "structure_rule_flags",
        "manipulation_flags": "structure_manipulation_flags",
        "conservation_ledger": "structure_conservation_ledger",
        "record_root": "structure_record_root",
    },
    "normalise": {
        "canonicalise": "tokens",
        "provenance_status": "tokens",
        "relations": "tokens",
        "invariants": "invariants",
        "report_hash": "report_hash",
        "seal": "signature",
        "cache_write": "versions",
    },
}

PII_MASK_KEYS = {"sanitized_bytes", "file_bytes"}


def _mask_output(value: Any) -> Any:
    """Drop raw byte payloads from SSE output previews (no secrets in UI)."""
    if isinstance(value, (bytes, bytearray)):
        return "<redacted>"
    if isinstance(value, dict):
        return {k: _mask_output(v) for k, v in value.items() if k not in PII_MASK_KEYS}
    if isinstance(value, list):
        return [_mask_output(v) for v in value]
    return value


def _extract_output(stage: str, task: str, result: dict) -> dict:
    key = STAGE_OUTPUT_KEYS.get(stage, {}).get(task)
    if not key:
        return {}
    value = result.get(key)
    return {key: _mask_output(value)}


class JobManager:
    def __init__(self, process_pool: Optional[ProcessPoolExecutor] = None, thread_pool: Optional[ThreadPoolExecutor] = None) -> None:
        self.jobs: dict[str, Job] = {}
        self._process_pool = process_pool
        self._thread_pool = thread_pool
        self._lock = asyncio.Lock()
        # ADR-039 P3-17: strong references so background tasks are not GC'd
        self._tasks: set = set()

    def start(self, job: "Job", file_bytes: bytes, filename: str, upload_id: str):
        """Run the pipeline in the background, keeping a strong task reference
        until it is done (the done-callback drops it, and the file bytes with it)."""
        job.upload_id = upload_id
        task = asyncio.create_task(self.run_pipeline(job, file_bytes, filename, upload_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def evict_expired(self, now: Optional[float] = None) -> int:
        """Drop finished jobs older than job_ttl_seconds (results stay in DB)."""
        now = time.time() if now is None else now
        ttl = float(getattr(config, "job_ttl_seconds", 3600))
        stale = [jid for jid, j in self.jobs.items() if j.finished_at is not None and now - j.finished_at > ttl]
        for jid in stale:
            self.jobs.pop(jid, None)
        return len(stale)

    async def _persist(self, job: "Job") -> None:
        import json
        from app import db
        try:
            await asyncio.to_thread(
                db.job_result_insert, job.job_id, job.upload_id, job.sha256, job.status,
                json.dumps(job.result) if job.result is not None else json.dumps({"error": job.error}),
            )
        except Exception:
            pass  # in-memory result still served; persistence is best-effort

    def create_job(self, filename: str, content_type: str, size: int, file_bytes: bytes) -> Job:
        job_id = str(uuid.uuid4())
        sha256 = hashlib.sha256(file_bytes).hexdigest()
        job = Job(
            job_id=job_id,
            filename=filename,
            content_type=content_type,
            size=size,
            sha256=sha256,
        )
        self.evict_expired()
        self.jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        self.evict_expired()
        return self.jobs.get(job_id)

    async def _emit(self, job: Job, stage: str, task: str, status: str, **kwargs) -> None:
        started = kwargs.pop("started_at", None)
        ended = kwargs.pop("ended_at", None)
        ms = kwargs.pop("ms", None)
        if started is None and status in ("running", "done", "failed"):
            started = time.time()
        if ms is None and started is not None and ended is not None:
            ms = round((ended - started) * 1000, 2)
        event = SubTaskEvent(
            job_id=job.job_id,
            stage=stage,
            task=task,
            status=status,
            started_at=started,
            ended_at=ended,
            ms=ms,
            output=kwargs.pop("output", None),
        )
        await job.queue.put(event)

    async def run_pipeline(self, job: Job, file_bytes: bytes, filename: str, upload_id: str) -> None:
        job.status = "processing"
        t0 = time.time()

        # Mark every sub-task pending up front
        for stage, tasks in STAGE_SUBTASKS.items():
            for task in tasks:
                await self._emit(job, stage, task, "pending")

        try:
            output = await run_phase1_async(
                file_bytes, filename, upload_id,
                process_pool=self._process_pool,
                thread_pool=self._thread_pool,
            )
            result = output.model_dump()
            job.result = result
            job.status = "complete"

            # Emit done per stage, distributing sub-task outputs
            for stage, tasks in STAGE_SUBTASKS.items():
                for task in tasks:
                    out = _extract_output(stage, task, result)
                    await self._emit(
                        job,
                        stage,
                        task,
                        "done",
                        started_at=t0,
                        ended_at=time.time(),
                        ms=round((time.time() - t0) * 1000, 2),
                        output=out,
                    )

            # Final seal event with integrity fields
            await self._emit(
                job,
                "normalise",
                "seal",
                "done",
                started_at=t0,
                ended_at=time.time(),
                ms=round((time.time() - t0) * 1000, 2),
                output={
                    "report_hash": result.get("report_hash"),
                    "signature": result.get("signature"),
                    "raw_sha256": result.get("raw_sha256"),
                    "sanitized_sha256": result.get("sanitized_sha256"),
                    "clean_artifact_sha256": result.get("clean_artifact_sha256"),
                },
            )
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.error = str(exc)
            for stage, tasks in STAGE_SUBTASKS.items():
                for task in tasks:
                    await self._emit(job, stage, task, "failed", output={"error": str(exc)})
        finally:
            job.finished_at = time.time()
            await self._persist(job)

    async def event_stream(self, job: Job):
        """Yield SSE events from the job queue until a terminal result event."""
        # Send an initial comment to keep the connection alive
        yield ": connected\n\n"
        while True:
            event = await job.queue.get()
            yield event.to_sse()
            # Stop streaming after the final seal done event
            if (
                event.stage == "normalise"
                and event.task == "seal"
                and event.status == "done"
            ):
                break
            if job.status == "error":
                break


job_manager: "JobManager | None" = None


def get_job_manager(process_pool: Optional[ProcessPoolExecutor] = None, thread_pool: Optional[ThreadPoolExecutor] = None) -> "JobManager":
    global job_manager
    if job_manager is None:
        job_manager = JobManager(process_pool=process_pool, thread_pool=thread_pool)
    return job_manager
