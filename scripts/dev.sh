#!/usr/bin/env bash
# EGCA local dev launcher for Linux/macOS (counterpart of scripts/dev.ps1).
#
#   scripts/dev.sh          start Postgres (docker compose), init the DB, run backend :8000 + frontend :5173
#   scripts/dev.sh stop     stop backend + frontend started by this script (Postgres keeps running)
#
# Needs: docker, Node/npm, and a Python 3.11 .venv built with `uv sync` (PaddleOCR has no 3.14 wheels).
# Logs: .dev/backend.log, .dev/frontend.log (git-ignored).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p .dev

stop() {
  for svc in backend frontend; do
    if [[ -f .dev/$svc.pid ]] && kill -0 "$(cat .dev/$svc.pid)" 2>/dev/null; then
      # each service runs in its own session (setsid): kill the whole group, so
      # npm's vite child does not keep port 5173
      kill -- "-$(cat .dev/$svc.pid)" 2>/dev/null || kill "$(cat .dev/$svc.pid)"
      echo "stopped $svc"
    fi
    rm -f .dev/$svc.pid
  done
}

if [[ "${1:-}" == "stop" ]]; then stop; exit 0; fi

[[ -x .venv/bin/python ]] || { echo "no .venv: run 'uv sync --python 3.11' first"; exit 1; }
[[ -f .env ]] || { echo "no .env: copy .env.example to .env and set SEAL_KEY"; exit 1; }
.venv/bin/python -c 'import sys; assert sys.version_info[:2] == (3, 11), sys.version' \
  || { echo ".venv must be Python 3.11 (PaddleOCR)"; exit 1; }

echo "==> Postgres"
docker compose up -d postgres >/dev/null
for _ in $(seq 1 30); do docker exec egca-postgres pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done

echo "==> init DB (idempotent: CREATE IF NOT EXISTS + scripts/migrations)"
set -a; . ./.env; set +a
PYTHONPATH=. .venv/bin/python -c "import scripts.init_db as i; i.init_db()"

stop
echo "==> backend  http://127.0.0.1:8000  (OCR model warm-up takes ~10-20 s)"
PYTHONPATH=. setsid nohup .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > .dev/backend.log 2>&1 &
echo $! > .dev/backend.pid

echo "==> frontend http://localhost:5173"
[[ -d frontend/node_modules ]] || npm --prefix frontend install
setsid nohup npm --prefix frontend run dev > .dev/frontend.log 2>&1 &
echo $! > .dev/frontend.pid

for _ in $(seq 1 60); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 1; done
curl -s http://127.0.0.1:8000/health | head -c 200; echo
echo "Open http://localhost:5173   (stop: scripts/dev.sh stop)"
