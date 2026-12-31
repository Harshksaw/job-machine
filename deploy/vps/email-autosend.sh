#!/bin/bash
# Every 5 min: send at most one Outbox draft that passes scripts/email_autosend.py checks.
# Authorized by Harsh 2026-12-30. Stop: touch ~/.jm-email-off
[ -f "$HOME/.jm-email-off" ] && exit 0
. "$(dirname "$0")/lib.sh"
out=$(in_app -e JM_EMAIL_AUTOSEND=1 -e JM_EMAIL_RESUME=/srv/app/data/Harsh_Saw_Resume.pdf job-machine \
  sh -c ".venv/bin/python scripts/email_autosend.py" 2>&1 | tail -1)
log email-autosend "$out"
