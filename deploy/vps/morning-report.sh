#!/bin/bash
# Daily 14:00 UTC (07:00 MST): ranked research from the last 14 hours, ineligible, unfinished.
# Report: /srv/app/data/reports/overnight-<date>.md
. "$(dirname "$0")/lib.sh"
out=$(in_app job-machine sh -c ".venv/bin/python scripts/overnight_report.py --hours 14 --out /srv/app/data/reports/overnight-\$(date +%F).md" 2>&1 | tail -3 | tr '\n' ' ')
log morning-report "$out"
