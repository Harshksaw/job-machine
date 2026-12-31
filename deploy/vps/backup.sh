#!/bin/bash
# Daily 03:30 UTC: Postgres dump to the data disk, keeps 14 days. Never put dumps in the repo.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
dir="${JM_BACKUP_DIR:-/mnt/data/backups/job-machine}"
mkdir -p "$dir"; umask 077
out="$dir/jm-$(date +%F).dump"
dc exec -T postgres pg_dump -Fc -U jobmachine jobmachine > "$out.tmp"
mv "$out.tmp" "$out"
find "$dir" -name 'jm-*.dump' -mtime +14 -delete
log backup "ok $(du -h "$out" | cut -f1) $out"
