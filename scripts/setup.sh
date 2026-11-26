#!/usr/bin/env bash
# Idempotent install of backend + dashboard dependencies, plus a prerequisite check.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [ ! -x "$ROOT/backend/.venv/bin/uvicorn" ]; then
  echo "• installing backend dependencies"
  python3 -m venv "$ROOT/backend/.venv"
  "$ROOT/backend/.venv/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
fi
if [ ! -d "$ROOT/web/node_modules" ]; then
  echo "• installing dashboard dependencies"
  (cd "$ROOT/web" && npm install --silent)
fi
for bin in git claude codex docker; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    case $bin in
      docker) echo "! docker not found: PoC validation is disabled until you install OrbStack/Colima/Docker Desktop" ;;
      claude|codex) echo "! $bin CLI not found: stages routed to it will fail (change routing in Settings)" ;;
      git) echo "✗ git is required"; exit 1 ;;
    esac
  fi
done
