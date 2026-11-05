#!/usr/bin/env bash
# One-command local start: builds the UI if needed, then serves everything on http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d backend/.venv ]; then
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements.txt
fi

if [ ! -d frontend/dist ] || [ -n "${REBUILD:-}" ]; then
  if command -v npm >/dev/null; then
    (cd frontend && npm install --silent && npm run build)
  else
    echo "npm not found and frontend/dist is missing. Install Node.js 18+ to build the UI." >&2
    exit 1
  fi
fi

cd backend
( sleep 2; command -v open >/dev/null && open http://localhost:8000 ) &
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
