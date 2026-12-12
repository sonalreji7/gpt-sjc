#!/usr/bin/env bash
# GPT-SJC — start API + web together (Linux / macOS / WSL2).
#
#   bash run/run_all.sh
#
# API  -> http://localhost:8000  (health: /health)
# Web  -> http://localhost:3000  (chat) and /admin (dashboard)
# Ctrl+C stops both. Logs stream into this terminal.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

cleanup() {
  echo ""
  echo "Stopping GPT-SJC…"
  kill "${API_PID:-}" "${WEB_PID:-}" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo "==> Starting API (uvicorn :8000)…"
# Run from apps/api so Settings loads apps/api/.env; PYTHONPATH exposes
# both the `app` package and the repo-root `ingestion` package.
( cd apps/api && PYTHONPATH="$ROOT:$ROOT/apps/api" "$ROOT/.venv/bin/python" \
    -m uvicorn app.main:app --host 127.0.0.1 --port 8000 ) &
API_PID=$!

echo "==> Starting web (Next.js :3000)…"
( cd apps/web && npm run dev -- --port 3000 --hostname 127.0.0.1 ) &
WEB_PID=$!

echo ""
echo "GPT-SJC is starting:"
echo "  Chat:  http://localhost:3000"
echo "  Admin: http://localhost:3000/admin   (dev-token sign-in: ADMIN_API_TOKEN from apps/api/.env)"
echo "  API:   http://localhost:8000/health"
echo "Press Ctrl+C to stop both."
wait
