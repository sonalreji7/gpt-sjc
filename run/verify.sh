#!/usr/bin/env bash
# GPT-Sjc — offline verification suite (no keys/network required).
#   bash run/verify.sh
# Runs: pytest, ruff, migration invariant checker, web lint + typecheck.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> Backend tests (pytest)"
.venv/bin/python -m pytest apps/api/tests -q

echo "==> Lint (ruff)"
.venv/bin/ruff check apps/api ingestion evaluation scripts/run_crawl.py

echo "==> Migration invariants (offline SQL checker)"
.venv/bin/python scripts/check_migration.py

echo "==> Web lint (eslint)"
npm --prefix apps/web run lint

echo "==> Web typecheck (tsc --noEmit)"
./apps/web/node_modules/.bin/tsc --noEmit -p apps/web/tsconfig.json

echo ""
echo "✅ All offline checks passed."
echo "   For the live multilingual evaluation (needs real keys in apps/api/.env):"
echo "     .venv/bin/python evaluation/run_evaluation.py"
