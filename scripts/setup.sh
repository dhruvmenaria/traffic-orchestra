#!/usr/bin/env bash
# Traffic Orchestra - one-time setup on Linux/macOS.
# Needs: uv (https://docs.astral.sh/uv/), Node.js 20+ and FFmpeg (e.g. `sudo apt install ffmpeg`).
set -euo pipefail
cd "$(dirname "$0")/.."
for tool in uv node npm ffmpeg ffprobe; do
  command -v "$tool" >/dev/null || { echo "$tool was not found on PATH" >&2; exit 1; }
done
echo "Creating .venv (Python 3.12, CPU PyTorch) from uv.lock..."
uv sync --frozen
echo "Installing and building the web interface..."
(cd frontend && npm ci && npm run build)
echo
echo "Done. Start the app with:  ./scripts/run.sh   then open http://127.0.0.1:8000"
echo "The first processing run downloads the RF-DETR Nano weights (~349 MB) into ./models."
