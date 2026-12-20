#!/usr/bin/env bash
# Traffic Orchestra - start the local server (API + worker + built web interface).
# Options via environment variables, e.g.  TO_DEVICE=cuda TO_PORT=8001 ./scripts/run.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] || { echo "Run ./scripts/setup.sh first" >&2; exit 1; }
[ -f frontend/out/index.html ] || echo "warning: frontend/out is missing - run setup.sh (or npm run build in frontend)" >&2
echo "Traffic Orchestra on http://127.0.0.1:${TO_PORT:-8000}  (Ctrl+C to stop)"
exec .venv/bin/python -m traffic_orchestra serve
