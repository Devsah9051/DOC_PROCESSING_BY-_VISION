"""Compat stage entrypoint: runs scripts/compat/check_contracts.py.

Adds both scripts/validate and scripts/compat to sys.path so the checker can
import _common and be importable as a module.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPAT = HERE.parent / "compat"
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE), str(COMPAT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_contracts  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(check_contracts.main())