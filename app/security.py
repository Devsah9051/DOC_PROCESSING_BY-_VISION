"""API guard (ADR-048): optional API key, upload rate limit, upload_id validation,
audit-log masking.

* API key: when the environment variable ``EGCA_API_KEY`` is set, every
  endpoint except /health and /metrics requires it - header ``X-API-Key``, or the
  query parameter ``api_key`` for GET requests a browser cannot add headers to
  (EventSource, <img>). Unset (local development) = open, as before.
* Rate limit: ``upload_rate_per_minute`` uploads per client address per minute
  (sliding window, in memory); 0 disables it.
* upload_id: client-supplied ids become the version-registry OWNER, so they are
  restricted to 1-64 characters of [A-Za-z0-9._:-].
* Audit log: original file names are personal data; /audit/log returns them
  masked (extension kept).
"""
from __future__ import annotations

import hmac
import os
import re
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Optional

from fastapi import HTTPException, Request

UPLOAD_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")
_FILENAME_KEYS = re.compile(r"filename|file_name|original_name", re.I)


def api_key() -> Optional[str]:
    k = os.environ.get("EGCA_API_KEY", "").strip()
    return k or None


async def require_api_key(request: Request) -> None:
    expected = api_key()
    if expected is None:
        return
    given = request.headers.get("x-api-key") or (
        request.query_params.get("api_key") if request.method == "GET" else None)
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="missing or invalid API key")


def validate_upload_id(upload_id: Optional[str]) -> Optional[str]:
    if upload_id is None or upload_id == "":
        return None
    if not UPLOAD_ID_RE.match(upload_id):
        raise HTTPException(status_code=422, detail="upload_id must be 1-64 characters of [A-Za-z0-9._:-]")
    return upload_id


class RateLimiter:
    def __init__(self) -> None:
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, per_minute: int, now: Optional[float] = None) -> None:
        if per_minute <= 0:
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > 60.0:
                q.popleft()
            if len(q) >= per_minute:
                raise HTTPException(status_code=429, detail="too many uploads, retry in a minute",
                                    headers={"Retry-After": "60"})
            q.append(now)
            if len(self._hits) > 10000:   # bounded memory
                for k in [k for k, v in self._hits.items() if not v]:
                    self._hits.pop(k, None)


upload_limiter = RateLimiter()


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _mask_name(v: Any) -> Any:
    if not isinstance(v, str) or not v:
        return v
    ext = os.path.splitext(v)[1][:10]
    return f"***{ext}"


def mask_audit(value: Any) -> Any:
    """Recursively mask file-name fields of audit entries."""
    if isinstance(value, dict):
        return {k: (_mask_name(v) if _FILENAME_KEYS.search(str(k)) else mask_audit(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_audit(v) for v in value]
    return value
