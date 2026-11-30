"""Orchestrator: run validation stages in order and aggregate via report.py.

Order: Preflight -> Lint -> Unit -> Integration -> Build -> Compat -> Report.
  * Preflight failure aborts (nothing else can run reliably).
  * Lint/Unit are collect-all (fail-fast OFF): always continue.
  * Build is fail-fast within the stage; the pipeline still reports.
  * --fast skips Integration + Build (no Docker/Node needed).

Exit code mirrors report.py: 0 only if all executed stages pass.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

FULL = ["preflight", "lint", "unit", "integration", "build", "compat", "report"]
FAST = ["preflight", "lint", "unit", "compat", "report"]


def _run(stage: str) -> int:
    if stage == "preflight":
        name = "preflight.py"
    elif stage == "report":
        name = "report.py"
    else:
        name = f"run_{stage}.py"
    script = HERE / name
    if not script.exists():
        print(f"[err] missing stage script: {script}", flush=True)
        return 1
    proc = subprocess.run([sys.executable, str(script)], cwd=str(ROOT))
    return proc.returncode


def main(argv: list[str]) -> int:
    fast = "--fast" in argv
    stages = [s for s in (FAST if fast else FULL) if s != "report"]
    print(f"[info] mode={'fast' if fast else 'full'} stages={stages + ['report']}", flush=True)
    for stage in stages:
        rc = _run(stage)
        if stage == "preflight" and rc != 0:
            print("[err] preflight failed; aborting", flush=True)
            return rc
        # lint/unit/integration/build/compat: continue to collect a full report
    # report.py runs last and sets the authoritative exit code.
    return _run("report")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))