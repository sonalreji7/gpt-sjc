# GPT-SJC — one-command pull + install (Windows PowerShell).
#
# Mirrors run/pull_and_install.sh for native Windows:
#   1. Clone the repo if needed, otherwise git pull the latest code
#   2. Create/load the Python venv and install API deps
#   3. Install web dependencies (npm)
#   4. Create apps/api/.env + apps/web/.env.local from examples if missing
#      (existing real env files are NEVER overwritten)
#
# Usage (from the repo root):
#   powershell -ExecutionPolicy Bypass -File run\pull_and_install.ps1
#   run\pull_and_install.ps1 -NoPull        # skip git pull
#
# Tip: WSL2 + Ubuntu is the smoothest Windows path — inside WSL use
# run/pull_and_install.sh instead. This script is for native Windows.
param([switch]$NoPull)

$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/sonalreji7/gpt-sjc.git"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "    [ok] $msg" -ForegroundColor Green }

# ---------------------------------------------------------------- 1. code ----
if (-not $NoPull) {
    Step "Fetching latest code"
    if (Test-Path ".git") {
        git pull --ff-only
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "git pull failed (dirty tree?). Continuing with local code."
        } else { Ok "repo updated" }
    } else {
        Step "Cloning $RepoUrl"
        $tmp = Join-Path $env:TEMP ("gptsjc-clone-" + [guid]::NewGuid().ToString("N"))
        git clone --depth 1 $RepoUrl $tmp
        Copy-Item -Path (Join-Path $tmp "*") -Destination $Root -Force -Recurse
        Remove-Item $tmp -Recurse -Force
        Ok "repo cloned"
    }
}

# --------------------------------------------------------- 2. prerequisites -
Step "Checking prerequisites"
foreach ($tool in @("git", "node", "npm", "py")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool not found. Install: git https://git-scm.com, Node 20+ https://nodejs.org, Python 3.12 https://www.python.org"
    }
}
Ok "git, node $(node --version), npm, python ready"

# ------------------------------------------------------------- 3. backend ----
Step "Backend: Python venv + dependencies"
if (-not (Test-Path ".venv")) {
    py -3.12 -m venv .venv
}
$py = Join-Path $Root ".venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install fastapi "uvicorn[standard]" pydantic pydantic-settings httpx `
    pymupdf python-multipart supabase pytest ruff mypy
Ok "API dependencies installed into .venv"

# ---------------------------------------------------------------- 4. web -----
Step "Frontend: npm dependencies"
Push-Location apps\web
npm install
Pop-Location
Ok "web dependencies installed"

# ---------------------------------------------------------------- 5. env -----
Step "Environment files (created only if missing)"
if (-not (Test-Path "apps\api\.env")) {
    Copy-Item ".env.example" "apps\api\.env"
    Ok "apps\api\.env created from .env.example — FILL IN YOUR REAL KEYS"
} else { Ok "apps\api\.env already exists (left untouched)" }

if (-not (Test-Path "apps\web\.env.local")) {
    Copy-Item "apps\web\.env.example" "apps\web\.env.local"
    Ok "apps\web\.env.local created from example — set NEXT_PUBLIC_* values"
} else { Ok "apps\web\.env.local already exists (left untouched)" }

Write-Host @"

GPT-SJC is installed.

Next steps:
  1. Fill REAL values in apps\api\.env:
       SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY
       GEMINI_API_KEY, ADMIN_API_TOKEN (long random string)
     and in apps\web\.env.local:
       NEXT_PUBLIC_API_URL=http://localhost:8000
       NEXT_PUBLIC_SUPABASE_URL / NEXT_PUBLIC_SUPABASE_ANON_KEY
     (Skipping Supabase still works offline: in-memory store + fake AI.)
  2. Apply database migrations 001 -> 002 -> 003 in the Supabase SQL Editor
     (see docs\deployment.md), and create the private documents bucket.
  3. Start everything:   .\run\run_all.ps1
     ...or individually:  .\run\run_api.ps1  /  .\run\run_web.ps1
  4. Open http://localhost:3000  (chat)  and  http://localhost:3000/admin

Verify:  .\run\verify.ps1
"@
