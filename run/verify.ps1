# GPT-SJC — offline verification suite (native Windows, no keys/network).
#   powershell -ExecutionPolicy Bypass -File run\verify.ps1
# Runs: pytest, ruff, migration invariant checker, web lint + typecheck.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$py = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "==> Backend tests (pytest)"
& $py -m pytest apps/api/tests -q
if ($LASTEXITCODE -ne 0) { throw "pytest failed" }

Write-Host "==> Lint (ruff)"
& $py -m ruff check apps/api ingestion evaluation scripts/run_crawl.py
if ($LASTEXITCODE -ne 0) { throw "ruff failed" }

Write-Host "==> Migration invariants (offline SQL checker)"
& $py scripts/check_migration.py
if ($LASTEXITCODE -ne 0) { throw "migration checker failed" }

Write-Host "==> Web lint (eslint)"
npm --prefix apps/web run lint
if ($LASTEXITCODE -ne 0) { throw "eslint failed" }

Write-Host "==> Web typecheck (tsc --noEmit)"
& ".\apps\web\node_modules\.bin\tsc.cmd" --noEmit -p apps/web/tsconfig.json
if ($LASTEXITCODE -ne 0) { throw "tsc failed" }

Write-Host ""
Write-Host "All offline checks passed." -ForegroundColor Green
Write-Host "For the live multilingual evaluation (needs real keys in apps\api\.env):"
Write-Host "  .\.venv\Scripts\python.exe evaluation\run_evaluation.py"
