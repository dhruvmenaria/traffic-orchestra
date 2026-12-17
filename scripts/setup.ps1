# Traffic Orchestra - one-time setup on Windows (PowerShell 5.1 or 7).
# Needs: uv (https://docs.astral.sh/uv/), Node.js 20+ and FFmpeg on PATH (e.g. `winget install Gyan.FFmpeg`).
# Native tools write progress to stderr, so failures are detected with $LASTEXITCODE, not $ErrorActionPreference.
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Step([string]$What, [scriptblock]$Command) {
    Write-Host "==> $What"
    & $Command
    if ($LASTEXITCODE -ne 0) { Write-Error "$What failed (exit code $LASTEXITCODE)"; exit $LASTEXITCODE }
}

foreach ($tool in "uv", "node", "npm", "ffmpeg", "ffprobe") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Write-Error "$tool was not found on PATH."; exit 1 }
}

Invoke-Step "Creating .venv (Python 3.12, CPU PyTorch) from uv.lock" { uv sync --frozen }
Push-Location frontend
Invoke-Step "Installing web interface dependencies" { npm ci }
Invoke-Step "Building the web interface" { npm run build }
Pop-Location

Write-Host ""
Write-Host "Done. Start the app with:  .\scripts\run.ps1   then open http://127.0.0.1:8000"
Write-Host "The first processing run downloads the RF-DETR Nano weights (~349 MB) into .\models."
