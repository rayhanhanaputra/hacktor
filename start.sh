#!/usr/bin/env bash
# Production: optimized dashboard build + backend. Data lives in backend/data.
#
#   ./start.sh                         local only   -> http://127.0.0.1:3000
#   HOST=0.0.0.0 PORT=3000 \
#   HACKTOR_PUBLIC_URL=https://hacktor.example.com ./start.sh
#                                      behind an HTTPS reverse proxy (see README "Hosting")
#
# The Python backend always binds to 127.0.0.1; only the dashboard server talks to it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-3000}"
"$ROOT/scripts/setup.sh"

if [ "$HOST" != "127.0.0.1" ] && [ "$HOST" != "localhost" ]; then
  case "${HACKTOR_PUBLIC_URL:-}" in
    https://*) ;;
    *) echo "✗ refusing to listen on $HOST without HACKTOR_PUBLIC_URL=https://… (login cookies must not travel over plain HTTP)"; exit 1 ;;
  esac
fi
USERS=$(cd "$ROOT/backend" && .venv/bin/python -c "from hacktor import db, auth; db.init(); auth.init(); print(auth.user_count())")
if [ "$USERS" = "0" ]; then
  echo "! no login account yet. Create one first:  ./scripts/create-user.sh rayhan"
fi

(cd "$ROOT/web" && npm run build >/dev/null)
trap 'kill 0' EXIT
(cd "$ROOT/backend" && .venv/bin/uvicorn hacktor.api:app --host 127.0.0.1 --port 8000 --log-level warning --proxy-headers) &
(cd "$ROOT/web" && npm run start -- --hostname "$HOST" --port "$PORT") &
echo "hacktor running: ${HACKTOR_PUBLIC_URL:-http://$HOST:$PORT}   (Ctrl+C to stop)"
wait
