#!/usr/bin/env bash
# GPT-Sjc environment setup.
#
# Creates a Python venv with uv, installs the API's dev dependencies, and
# copies .env.example to apps/api/.env if missing. Never commits secrets.
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
    echo "uv not found. Install it: https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi

# --- Python venv (project-standard location, excluded via .gitignore) -----
if [ ! -d .venv ]; then
    uv venv --python 3.12 .venv
fi

# Install the API's dependencies into the venv.
uv pip install \
    --python .venv/bin/python \
    fastapi "uvicorn[standard]" pydantic pydantic-settings httpx \
    pymupdf python-multipart \
    pytest ruff mypy

# --- Backend env ------------------------------------------------------------
if [ ! -f apps/api/.env ]; then
    cp .env.example apps/api/.env
    echo "Wrote apps/api/.env from .env.example — fill in real values there."
fi

echo ""
echo "Done. Next steps:"
echo "  1. Fill in apps/api/.env (Supabase keys, GEMINI_API_KEY) as needed."
echo "  2. Apply database/migrations/*.sql to your Supabase project (see README.md)."
echo "  3. Run the API:  .venv/bin/python -m uvicorn app.main:app --app-dir apps/api --reload"
