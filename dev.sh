#!/usr/bin/env bash
# Development: backend with auto-reload + Next.js dev server.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
"$ROOT/scripts/setup.sh"
trap 'kill 0' EXIT
(cd "$ROOT/backend" && .venv/bin/uvicorn hacktor.api:app --host 127.0.0.1 --port 8000 --reload --reload-dir hacktor) &
(cd "$ROOT/web" && npm run dev -- --hostname 127.0.0.1 --port 3000) &
echo "dashboard: http://127.0.0.1:3000"
wait
