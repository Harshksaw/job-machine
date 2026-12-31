#!/bin/bash
# Shared setup for the VPS cron jobs in this folder. Sourced, never run directly.
# Logs go to one folder on the data disk; deploy/vps/logrotate.conf rotates them.
JM_REPO="${JM_REPO:-$HOME/job-machine}"
JM_LOG_DIR="${JM_LOG_DIR:-/mnt/data/logs/job-machine}"
JM_ENV="resume-tailor-service/.env.vps"
mkdir -p "$JM_LOG_DIR"
cd "$JM_REPO" || exit 1
dc() { docker compose --env-file "$JM_ENV" -f docker-compose.vps.yml "$@"; }
# Run a command inside the service container against its own API.
in_app() { dc exec -T -e JOB_MACHINE_API=http://127.0.0.1:8420 "$@"; }
# log <name> <message...>: one timestamped line in $JM_LOG_DIR/<name>.log
log() { local n="$1"; shift; echo "$(date -u +%FT%TZ) $*" >> "$JM_LOG_DIR/$n.log"; }
