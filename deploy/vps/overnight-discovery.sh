#!/bin/bash
# Every 45 min: job searches, research reconciler, outreach queue, apply sheets
# (scripts/overnight_discovery.py). Sheets land in /srv/app/data/apply-sheets/.
. "$(dirname "$0")/lib.sh"
out=$(in_app job-machine sh -c ".venv/bin/python scripts/overnight_discovery.py --sheets-out /srv/app/data/apply-sheets" 2>&1 | tail -1)
log overnight-discovery "$out"
