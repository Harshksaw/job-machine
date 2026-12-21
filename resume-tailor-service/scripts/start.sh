#!/usr/bin/env bash
# One command to run the FastAPI service locally, bound to loopback. Ctrl-C stops it.
set -euo pipefail
cd "$(dirname "$0")/.."

# Load .env (database URL and keys).
if [ -f .env ]; then set -a; . ./.env; set +a; fi

uv sync

JM_HOST="${JOB_MACHINE_HOST:-127.0.0.1}"
JM_PORT="${JOB_MACHINE_PORT:-8420}"
echo "Starting API on http://${JM_HOST}:${JM_PORT} …"
uv run uvicorn app.main:app --host "$JM_HOST" --port "$JM_PORT"
