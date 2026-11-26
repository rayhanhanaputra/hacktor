#!/usr/bin/env bash
# Create a hacktor login (prompts for the password; it is never echoed or logged).
#   ./scripts/create-user.sh admin
#   ./scripts/create-user.sh admin --passwd     # change an existing password
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="${1:?usage: create-user.sh <username> [--passwd]}"
CMD=add
[ "${2:-}" = "--passwd" ] && CMD=passwd
"$ROOT/scripts/setup.sh" >/dev/null
cd "$ROOT/backend" && exec .venv/bin/python -m hacktor.users "$CMD" "$USER_NAME"
