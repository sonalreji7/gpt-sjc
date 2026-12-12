# GPT-SJC — start API + web together (native Windows).
#   powershell -ExecutionPolicy Bypass -File run\run_all.ps1
# API -> http://localhost:8000   Web -> http://localhost:3000
# Ctrl+C stops both (jobs are closed when the window exits).

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "==> Starting API (uvicorn :8000)..."
$apiJob = Start-Job -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root "apps\api")
    $env:PYTHONPATH = "$root;$root\apps\api"
    & (Join-Path $root ".venv\Scripts\python.exe") -m uvicorn app.main:app --host 127.0.0.1 --port 8000
} -ArgumentList $Root

Write-Host "==> Starting web (Next.js :3000)..."
$webJob = Start-Job -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root "apps\web")
    npm run dev -- --port 3000 --hostname 127.0.0.1
} -ArgumentList $Root

Write-Host ""
Write-Host "GPT-SJC is starting:"
Write-Host "  Chat:  http://localhost:3000"
Write-Host "  Admin: http://localhost:3000/admin"
Write-Host "  API:   http://localhost:8000/health"
Write-Host "Closing this window stops both. Press Ctrl+C to stop here."

try {
    while ($true) {
        Start-Sleep -Seconds 2
        foreach ($job in @($apiJob, $webJob)) {
            if ($job.State -eq "Failed") {
                Receive-Job $job -Keep | ForEach-Object { Write-Host $_ }
                throw "A GPT-SJC process failed. See output above."
            }
        }
    }
} finally {
    Stop-Job $apiJob, $webJob -ErrorAction SilentlyContinue
    Remove-Job $apiJob, $webJob -Force -ErrorAction SilentlyContinue
}
