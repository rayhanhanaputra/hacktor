#!/usr/bin/env bash
# Consistent online backup of the hacktor database; keeps the last 14.
# Cron (as the hacktor user):  15 3 * * * /opt/hacktor/deploy/backup.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DB="$ROOT/backend/data/hacktor.db"
DEST="${BACKUP_DIR:-$ROOT/backend/data/backups}"
mkdir -p "$DEST"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
"$ROOT/backend/.venv/bin/python" - "$DB" "$DEST/hacktor-$STAMP.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PY
gzip "$DEST/hacktor-$STAMP.db"
chmod 600 "$DEST/hacktor-$STAMP.db.gz"
ls -1t "$DEST"/hacktor-*.db.gz | tail -n +15 | xargs -r rm --
echo "backup: $DEST/hacktor-$STAMP.db.gz"
