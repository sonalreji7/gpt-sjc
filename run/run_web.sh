#!/usr/bin/env bash
# GPT-SJC — start only the Next.js web app (Linux / macOS / WSL2).
#   bash run/run_web.sh            # http://localhost:3000
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/apps/web"
exec npm run dev -- --port 3000 --hostname 127.0.0.1 "$@"
