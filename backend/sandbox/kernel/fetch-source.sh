#!/bin/bash
# Fetch exactly one commit of the audited kernel into the /src volume.
# Runs in its own container WITH network (git only); builds and PoCs never have network.
# A Docker volume is case-sensitive, unlike a default macOS disk (the kernel has
# files differing only by case, e.g. xt_CONNMARK.h / xt_connmark.h).
set -euo pipefail
: "${REPO_URL:?}" "${COMMIT:?}"
if [ -f /src/.hacktor-commit ] && [ "$(cat /src/.hacktor-commit)" = "$COMMIT" ]; then
  echo "source already at $COMMIT"; exit 0
fi
find /src -mindepth 1 -delete
cd /src
git init -q
git -c protocol.version=2 fetch -q --depth 1 --no-tags "$REPO_URL" "$COMMIT"
git checkout -q FETCH_HEAD
echo "$COMMIT" > /src/.hacktor-commit
echo "fetched $(git rev-parse HEAD)"
