# GPT-SJC — start only the FastAPI backend (native Windows).
#   powershell -ExecutionPolicy Bypass -File run\run_api.ps1
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$ExtraArgs)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $Root "apps\api")
$env:PYTHONPATH = "$Root;$Root\apps\api"
& (Join-Path $Root ".venv\Scripts\python.exe") -m uvicorn app.main:app `
    --host 127.0.0.1 --port 8000 @ExtraArgs
