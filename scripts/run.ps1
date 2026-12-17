# Traffic Orchestra - start the local server (API + worker + built web interface) on Windows.
# Options via environment variables, e.g.  $env:TO_DEVICE = "cuda";  $env:TO_PORT = "8001"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Error "Run .\scripts\setup.ps1 first."; exit 1 }
if (-not (Test-Path "frontend\out\index.html")) { Write-Warning "frontend\out is missing - run setup.ps1 (or npm run build in frontend)." }
$port = if ($env:TO_PORT) { $env:TO_PORT } else { "8000" }
Write-Host "Traffic Orchestra on http://127.0.0.1:$port  (Ctrl+C to stop)"
.\.venv\Scripts\python.exe -m traffic_orchestra serve
exit $LASTEXITCODE
