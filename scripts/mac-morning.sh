#!/bin/bash
# Mac side of the day, after the VPS worked overnight. Nothing here submits or sends.
#   scripts/mac-morning.sh          run every step
#   scripts/mac-morning.sh fill     only the form fill step
# Needs: Mac awake, Tailscale up, ~/.jm-remote, Ego Lite logged in to LinkedIn.
set -u
export PATH="$HOME/bin:$HOME/.local/bin:$PATH"
source ~/.jm-remote
SVC="$HOME/job-machine/resume-tailor-service"
LOG="$HOME/job-machine/logs/mac-morning-$(date +%F).log"
mkdir -p "$(dirname "$LOG")"
step() { echo "== $(date +%H:%M) $*" | tee -a "$LOG"; }
want() { [ -z "${1:-}" ] || [ "${ONLY:-}" = "$1" ] || [ -z "${ONLY:-}" ]; }
ONLY="${1:-}"

curl -s -m 10 "$JOB_MACHINE_API/health" | grep -q ok || { echo "VPS not reachable over Tailscale" | tee -a "$LOG"; exit 1; }

if [ -z "$ONLY" ] || [ "$ONLY" = report ]; then
  step "1. overnight report + resume suggestions (suggestions only, nothing edited)"
  jm-report now 2>&1 | tee -a "$LOG"
fi

if [ -z "$ONLY" ] || [ "$ONLY" = linkedin ]; then
  step "2. LinkedIn sweep and JD backfill (residential IP), then auto_capture"
  jm-run linkedin 2>&1 | tee -a "$LOG"
fi

if [ -z "$ONLY" ] || [ "$ONLY" = retry ]; then
  step "3. retry short JD failures now that the backfill ran, then reconcile"
  jm-run retry 2>&1 | tee -a "$LOG"
  jm-run reconcile 2>&1 | tee -a "$LOG"
fi

if [ -z "$ONLY" ] || [ "$ONLY" = fill ]; then
  step "4. fill forms for ready dossiers (dry run first, fills stop at handoff, never submit)"
  (cd "$SVC" && .venv/bin/python scripts/mac_fill_worker.py --once --dry-run) 2>&1 | tee -a "$LOG"
  (cd "$SVC" && .venv/bin/python scripts/mac_fill_worker.py --once --limit 5) 2>&1 | tee -a "$LOG"
fi

step "status"
jm-status 2>&1 | tee -a "$LOG"
echo "Next for Harsh: open each filled Ego Lite space, review, press Submit yourself. Resume changes: read logs/overnight-report-latest.md and approve any edit before it is used."
