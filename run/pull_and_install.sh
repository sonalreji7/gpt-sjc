#!/usr/bin/env bash
# GPT-SJC — one-command pull + install (Linux / macOS / WSL2).
#
# What it does:
#   1. Clone the repo if needed, otherwise git pull the latest code
#   2. Create/load the Python venv with uv and install API deps
#   3. Install web dependencies (npm)
#   4. Create apps/api/.env + apps/web/.env.local from examples if missing
#      (your existing real env files are NEVER overwritten)
#
# Usage:
#   bash run/pull_and_install.sh            # from the repo root
#   bash run/pull_and_install.sh --no-pull  # skip git pull (offline/dev)
#
# After it finishes, fill in apps/api/.env with your real keys
# (Supabase URL/keys, GEMINI_API_KEY, ADMIN_API_TOKEN) and run:
#   bash run/run_all.sh
set -euo pipefail

REPO_URL="https://github.com/sonalreji7/gpt-sjc.git"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

NO_PULL=0
for arg in "$@"; do
  case "$arg" in
    --no-pull) NO_PULL=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
ok()   { printf '    ✓ %s\n' "$*"; }

# ---------------------------------------------------------------- 1. code ----
if [ "$NO_PULL" -eq 0 ]; then
  step "Fetching latest code"
  if [ -d .git ]; then
    git pull --ff-only || {
      echo "    ! git pull failed (dirty tree or diverged branch?). Continuing with local code." >&2
    }
    ok "repo updated (or kept local if pull was not possible)"
  else
    step "Cloning $REPO_URL"
    tmpdir="$(mktemp -d)"
    git clone --depth 1 "$REPO_URL" "$tmpdir/repo"
    # Move cloned tree into the current directory (run folder included).
    shopt -s dotglob nullglob
    entries=("$tmpdir/repo"/*)
    for e in "${entries[@]}"; do mv "$e" ./; done
    rm -rf "$tmpdir"
    ok "repo cloned"
  fi
fi

# --------------------------------------------------------- 2. prerequisites -
step "Checking prerequisites"
command -v git  >/dev/null || { echo "git is required" >&2; exit 1; }
command -v node >/dev/null || { echo "Node 20+ is required: https://nodejs.org" >&2; exit 1; }
command -v npm  >/dev/null || { echo "npm is required (comes with Node)" >&2; exit 1; }
if ! command -v uv >/dev/null 2>&1; then
  echo "    ! uv not found — installing uv (https://docs.astral.sh/uv/)"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
ok "git, node $(node --version), npm, uv ready"

# ------------------------------------------------------------- 3. backend ----
step "Backend: Python venv + dependencies (uv)"
if [ ! -d .venv ]; then
  uv venv --python 3.12 .venv
fi
# shellcheck disable=SC1091
. .venv/bin/activate
uv pip install \
  fastapi "uvicorn[standard]" pydantic pydantic-settings httpx \
  pymupdf python-multipart supabase \
  pytest ruff mypy
ok "API dependencies installed into .venv"

# ---------------------------------------------------------------- 4. web -----
step "Frontend: npm dependencies"
( cd apps/web && npm install )
ok "web dependencies installed"

# ---------------------------------------------------------------- 5. env -----
step "Environment files (created only if missing)"
if [ ! -f apps/api/.env ]; then
  cp .env.example apps/api/.env
  ok "apps/api/.env created from .env.example — FILL IN YOUR REAL KEYS"
else
  ok "apps/api/.env already exists (left untouched)"
fi
if [ ! -f apps/web/.env.local ]; then
  cp apps/web/.env.example apps/web/.env.local
  ok "apps/web/.env.local created from example — set NEXT_PUBLIC_* values"
else
  ok "apps/web/.env.local already exists (left untouched)"
fi

cat <<'EOF'

✅ GPT-SJC is installed.

Next steps:
  1. Fill REAL values in apps/api/.env:
       SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY
       GEMINI_API_KEY, ADMIN_API_TOKEN (long random string)
     and in apps/web/.env.local:
       NEXT_PUBLIC_API_URL=http://localhost:8000
       NEXT_PUBLIC_SUPABASE_URL / NEXT_PUBLIC_SUPABASE_ANON_KEY
     (Skipping Supabase still works offline: in-memory store + fake AI.)
  2. Apply database migrations 001 → 002 → 003 in the Supabase SQL Editor
     (see docs/deployment.md), and create the private `documents` bucket.
  3. Start everything:   bash run/run_all.sh
     ...or individually:  bash run/run_api.sh   /   bash run/run_web.sh
  4. Open http://localhost:3000  (chat)  and  http://localhost:3000/admin

Verify:  bash run/verify.sh
EOF
