#!/usr/bin/env bash
# GPT-Sjc — start only the FastAPI backend (Linux / macOS / WSL2).
#   bash run/run_api.sh            # http://localhost:8000
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/apps/api"
exec env PYTHONPATH="$ROOT:$ROOT/apps/api" "$ROOT/.venv/bin/python" \
  -m uvicorn app.main:app --host 127.0.0.1 --port 8000 "$@"
