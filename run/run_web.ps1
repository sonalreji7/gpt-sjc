# GPT-Sjc — start only the Next.js web app (native Windows).
#   powershell -ExecutionPolicy Bypass -File run\run_web.ps1
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$ExtraArgs)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $Root "apps\web")
npm run dev -- --port 3000 --hostname 127.0.0.1 @ExtraArgs
