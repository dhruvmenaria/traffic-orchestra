# Optional: replace the CPU PyTorch wheels in .venv with CUDA wheels (NVIDIA GPU + recent driver required).
# Tested on this project with torch 2.14.1+cu130 / torchvision 0.29.1+cu130 on an RTX 2050 (driver 592, CUDA 13.1).
# Afterwards run the app with run.ps1 (NOT `uv sync`, which would restore the CPU wheels from uv.lock).
# To go back to CPU:  uv sync --frozen
param([string]$Index = "https://download.pytorch.org/whl/cu130")
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Error "Run .\scripts\setup.ps1 first."; exit 1 }

Write-Host "==> Installing CUDA builds of torch and torchvision from $Index"
uv pip install --python .venv\Scripts\python.exe --reinstall torch torchvision --index-url $Index
if ($LASTEXITCODE -ne 0) { Write-Error "Installing CUDA wheels failed (exit code $LASTEXITCODE)"; exit $LASTEXITCODE }

.\.venv\Scripts\python.exe -c "import torch; ok = torch.cuda.is_available(); print('torch', torch.__version__, '| CUDA available:', ok, '|', torch.cuda.get_device_name(0) if ok else 'no GPU visible'); raise SystemExit(0 if ok else 3)"
if ($LASTEXITCODE -ne 0) { Write-Warning "CUDA is not available to PyTorch - check the NVIDIA driver. The app will fall back to CPU." }
Write-Host 'Start with:  $env:TO_DEVICE = "cuda"; .\scripts\run.ps1   (TO_DEVICE=auto also picks the GPU when available)'
