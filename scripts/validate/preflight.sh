#!/usr/bin/env bash
# Preflight stage entrypoint (Linux/macOS/CI). Delegates to the cross-platform
# Python implementation so behaviour is identical on Windows.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
cd "$ROOT"
exec "${PYTHON:-python3}" "$HERE/preflight.py" "$@"