#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATIC_INDEX="$REPO_ROOT/backend/labops/static/index.html"

if [ ! -f "$STATIC_INDEX" ]; then
  echo "[LabOps] Building frontend static bundle..."
  npm --prefix "$REPO_ROOT/frontend" install
  npm --prefix "$REPO_ROOT/frontend" run build
fi

if [ ! -x "$REPO_ROOT/backend/.venv/bin/python" ]; then
  echo "[LabOps] Syncing Python virtual environment..."
  uv sync --directory "$REPO_ROOT/backend"
fi

echo "[LabOps] Starting server at http://127.0.0.1:4185/ ..."
exec "$REPO_ROOT/backend/.venv/bin/python" -m labops.cli "$@"
