"""Shared helpers for the EGCA Git-Pull Validation & Compatibility Gate.

Cross-platform (Windows PowerShell + Linux/macOS). No third-party deps.
All stages persist progress to a state file so report.py can aggregate a
deterministic, ranked report regardless of which stages executed.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VALIDATE_DIR = ROOT / "scripts" / "validate"
STATE_DIR = ROOT / ".validate"
STATE_FILE = STATE_DIR / "state.json"
ARTIFACT_DIR = ROOT / ".validate" / "artifacts"

# Ordered stages and their weights (sum == 100).
STAGES: list[tuple[str, int]] = [
    ("preflight", 5),
    ("lint", 15),
    ("unit", 25),
    ("integration", 20),
    ("build", 15),
    ("compat", 20),
]
STAGE_WEIGHTS = dict(STAGES)
STAGE_ORDER = [name for name, _ in STAGES]

SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
BLOCKING_SEVERITIES = {"CRITICAL", "HIGH"}


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_state() -> dict:
    state = _read_json(STATE_FILE)
    state.setdefault("stages", {})
    state.setdefault("issues", [])
    return state


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def reset_state() -> dict:
    state = {"stages": {}, "issues": [], "started_at": time.time()}
    save_state(state)
    return state


def emit_stage(name: str, pct: float, status: str = "PASS") -> None:
    """Print the machine line and persist stage result.

    Emits exactly: ``STAGE <name> <pct>%``
    """
    pct_i = int(round(pct))
    print(f"STAGE {name} {pct_i}%", flush=True)
    state = load_state()
    state["stages"][name] = {
        "status": status,
        "pct": pct_i,
        **(state["stages"].get(name) or {}),
    }
    # status/pct are authoritative from this call
    state["stages"][name]["status"] = status
    state["stages"][name]["pct"] = pct_i
    save_state(state)


def record_issue(
    issue_id: str,
    stage: str,
    category: str,
    severity: str,
    message: str,
    suspected_cause: str = "",
    evidence: str = "",
    file: str = "",
    line: int | None = None,
) -> None:
    state = load_state()
    state["issues"].append(
        {
            "id": issue_id,
            "stage": stage,
            "category": category,
            "severity": severity.upper(),
            "message": message,
            "suspected_cause": suspected_cause,
            "evidence": evidence,
            "file": file,
            "line": line,
        }
    )
    save_state(state)


def set_stage_meta(name: str, **meta) -> None:
    state = load_state()
    entry = state["stages"].setdefault(name, {})
    entry.update(meta)
    save_state(state)


def which(name: str) -> str | None:
    return shutil.which(name)


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 900, env: dict | None = None):
    """Run a command, never raising. Returns (rc, stdout, stderr)."""
    e = os.environ.copy()
    if env:
        e.update(env)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd or ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=e,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s: {' '.join(cmd)}"
    except Exception as exc:  # pragma: no cover - defensive
        return 1, "", str(exc)


def write_artifact(name: str, data) -> Path:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    path = ARTIFACT_DIR / name
    if isinstance(data, (dict, list)):
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    else:
        path.write_text(str(data), encoding="utf-8")
    return path


def pct(passed: int, total: int) -> float:
    if total <= 0:
        return 100.0
    return round(100.0 * passed / total, 1)


def info(msg: str) -> None:
    print(f"[info] {msg}", flush=True)


def ok(msg: str) -> None:
    print(f"[ok]   {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[warn] {msg}", flush=True)


def err(msg: str) -> None:
    print(f"[err]  {msg}", flush=True)


def header(title: str) -> None:
    bar = "=" * max(8, len(title) + 4)
    print(f"\n{bar}\n  {title}\n{bar}", flush=True)


def is_windows() -> bool:
    return platform.system() == "Windows"