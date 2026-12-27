#!/usr/bin/env bash
# Supervised Mac autonomous cycle for Job Machine (paired with the 24/7 VPS reconciler).
# Designed to be run every 15 minutes by launchd (com.jobmachine.mac-loop) or by hand:
#   scripts/mac-autonomous-loop.sh              # full cycle (fill + gated submit + cleanup + digest)
#   scripts/mac-autonomous-loop.sh --no-submit  # fill + handoff only, never press Submit
#   scripts/mac-autonomous-loop.sh --dry-run    # log what would run without side effects
#   scripts/mac-autonomous-loop.sh --no-jobright # skip the Jobright collector this cycle
set -u

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SVC="$REPO_ROOT/resume-tailor-service"
PY="$SVC/.venv/bin/python"
LOG_DIR="$REPO_ROOT/logs"
LOCK_DIR="$LOG_DIR/.mac-autonomous-loop.lock"
LOCK_PID="$LOCK_DIR/pid"
LINKEDIN_STAMP="$LOG_DIR/.last-linkedin-sweep"
LINKEDIN_INTERVAL="${JM_LINKEDIN_INTERVAL_S:-14400}"
MIN_FIT="${JM_MIN_FIT:-6}"
FILL_LIMIT="${JM_FILL_LIMIT:-5}"
SUBMIT_LIMIT="${JM_SUBMIT_LIMIT:-5}"

DRY_RUN=0
NO_SUBMIT=0
NO_LINKEDIN=0
NO_JOBRIGHT=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --no-submit) NO_SUBMIT=1 ;;
    --no-linkedin) NO_LINKEDIN=1 ;;
    --no-jobright) NO_JOBRIGHT=1 ;;
    *) echo "Unknown flag: $arg" >&2; exit 2 ;;
  esac
done

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/bin:$HOME/.local/bin:$PATH"
mkdir -p "$LOG_DIR"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

# Lockfile with stale-PID recovery so overlapping intervals never fight over Ego Lite.
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  if [ -f "$LOCK_PID" ]; then
    OLD_PID="$(cat "$LOCK_PID" 2>/dev/null || true)"
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
      log "already running (pid $OLD_PID); skipping cycle"
      exit 0
    fi
  fi
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR" || exit 0
fi
echo "$$" > "$LOCK_PID"
trap 'rm -rf "$LOCK_DIR"' EXIT

if [ -f "$HOME/.jm-remote" ]; then
  # shellcheck disable=SC1091
  source "$HOME/.jm-remote"
fi

# Outreach sender settings (JM_OUTREACH_LIVE, JM_OUTREACH_HOURS, caps). Delete the file or set
# JM_OUTREACH_LIVE=0 in it to go back to dry run.
if [ -f "$HOME/.jm-outreach" ]; then
  # shellcheck disable=SC1091
  source "$HOME/.jm-outreach"
fi

# Jobright collector settings (JM_JOBRIGHT=off|dry|live, JM_JOBRIGHT_DAILY_CAP, JM_JOBRIGHT_INTERVAL_H).
if [ -f "$HOME/.jm-jobright" ]; then
  # shellcheck disable=SC1091
  source "$HOME/.jm-jobright"
fi

if [ -z "${JOB_MACHINE_API:-}" ]; then
  log "JOB_MACHINE_API not set (missing ~/.jm-remote); skipping cycle"
  exit 0
fi

if ! curl -s -m 10 "$JOB_MACHINE_API/health" | grep -q ok; then
  log "VPS not reachable at $JOB_MACHINE_API; skipping cycle"
  exit 0
fi

if [ ! -x "$PY" ]; then
  log "venv python missing at $PY"
  exit 1
fi

run_step() {
  local label="$1"; shift
  log "step: $label"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "  [dry-run] $*"
    return 0
  fi
  "$@" || log "  WARN: $label exited $?"
}

run_ego_script() {
  local label="$1"
  local script="$2"
  log "step: $label"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "  [dry-run] ego-browser nodejs < $script"
    return 0
  fi
  ego-browser nodejs < "$script" || log "  WARN: $label exited $?"
}

cd "$SVC" || exit 1

# 1. Mark ready dossiers applied from Gmail confirmations before filling.
if [ -f "$SVC/scripts/gmail_mark_applied.py" ]; then
  run_step "gmail_mark_applied" "$PY" scripts/gmail_mark_applied.py
fi

# LinkedIn stop switch (outreach sender): a CAPTCHA, restriction or invite limit turns off
# every LinkedIn step below, not only sending. Clear with: scripts/outreach_send.py --clear
LINKEDIN_OK=1
if [ -f "$SVC/scripts/outreach_send.py" ] && ! "$PY" "$SVC/scripts/outreach_send.py" --linkedin-ok; then
  LINKEDIN_OK=0
  log "LinkedIn steps off this cycle (outreach stop switch)"
fi

# 2. Resolve LinkedIn ready links to external ATS forms in Ego Lite.
if [ "$LINKEDIN_OK" -eq 1 ] && [ -f "$SVC/scripts/linkedin_apply_links.mjs" ] && command -v ego-browser >/dev/null 2>&1; then
  run_ego_script "linkedin_apply_links" "$SVC/scripts/linkedin_apply_links.mjs"
fi

# 3. Quick Fill supported ATS forms (Ashby, Greenhouse, Lever, Wellfound).
run_step "mac_fill_worker" "$PY" scripts/mac_fill_worker.py --once --min-fit "$MIN_FIT" --limit "$FILL_LIMIT"

# 4. Submit quick-filled forms that pass every gate, then mark applied on confirmation.
if [ "$NO_SUBMIT" -eq 0 ] && [ -f "$SVC/scripts/submit_ready_fills.py" ]; then
  run_step "submit_ready_fills" "$PY" scripts/submit_ready_fills.py --limit "$SUBMIT_LIMIT"
fi

# 5. Close finished Ego Lite spaces so tabs do not pile up.
if [ -f "$SVC/scripts/close_done_spaces.py" ]; then
  run_step "close_done_spaces" "$PY" scripts/close_done_spaces.py
fi

# 6. Throttled LinkedIn discovery sweep (default every 4 hours, residential IP).
if [ "$NO_LINKEDIN" -eq 0 ] && [ "$LINKEDIN_OK" -eq 1 ] && [ -f "$SVC/scripts/linkedin_browser_sweep.mjs" ] && command -v ego-browser >/dev/null 2>&1; then
  NOW_S="$(date +%s)"
  LAST_S=0
  if [ -f "$LINKEDIN_STAMP" ]; then
    LAST_S="$(cat "$LINKEDIN_STAMP" 2>/dev/null || echo 0)"
  fi
  if [ $((NOW_S - LAST_S)) -ge "$LINKEDIN_INTERVAL" ]; then
    run_ego_script "linkedin_browser_sweep" "$SVC/scripts/linkedin_browser_sweep.mjs"
    if [ "$DRY_RUN" -eq 0 ]; then
      echo "$NOW_S" > "$LINKEDIN_STAMP"
      # Kick VPS auto_capture + reconciler so newly discovered roles enter the packet/outreach pipeline.
      AUTH_H="Authorization: Bearer ${JOB_MACHINE_API_TOKEN:-}"
      curl -s -m 30 -X POST -H "$AUTH_H" -H "X-Job-Machine: dashboard" -H "Content-Type: application/json" \
        -d '{"pipeline":"auto_capture"}' "$JOB_MACHINE_API/api/pipeline/runs" >/dev/null || true
      curl -s -m 30 -X POST -H "$AUTH_H" -H "X-Job-Machine: dashboard" -H "Content-Type: application/json" \
        -d '{"dry_run":false}' "$JOB_MACHINE_API/api/pipeline/reconciler/run" >/dev/null || true
    fi
  fi
fi

# 6b. Jobright collection: Harsh's recommended feed (his saved filters) in Ego Lite. Off unless
#     JM_JOBRIGHT is dry or live. The script paces itself (one run per JM_JOBRIGHT_INTERVAL_H hours,
#     at most JM_JOBRIGHT_DAILY_CAP new dossiers a day) and stops on a login wall or CAPTCHA.
JOBRIGHT_MODE="${JM_JOBRIGHT:-off}"
if [ "$NO_JOBRIGHT" -eq 0 ] && [ "$JOBRIGHT_MODE" != "off" ] && [ -f "$SVC/scripts/jobright_collect.py" ] && command -v ego-browser >/dev/null 2>&1; then
  if [ "$JOBRIGHT_MODE" = "live" ]; then
    run_step "jobright_collect" "$PY" scripts/jobright_collect.py
  else
    run_step "jobright_collect (dry run)" "$PY" scripts/jobright_collect.py --dry-run
  fi
fi

# 8. Paced LinkedIn outreach: at most one note Harsh approved, in send hours, after a random gap.
#    Dry run (logs only, no browser) unless JM_OUTREACH_LIVE=1. Caps and hours: JM_OUTREACH_*.
if [ "$NO_LINKEDIN" -eq 0 ] && [ "$LINKEDIN_OK" -eq 1 ] && [ -f "$SVC/scripts/outreach_send.py" ]; then
  if [ "${JM_OUTREACH_LIVE:-0}" = "1" ] && [ "$DRY_RUN" -eq 0 ]; then
    run_step "outreach_send" "$PY" scripts/outreach_send.py
  else
    run_step "outreach_send (dry run)" "$PY" scripts/outreach_send.py --dry-run
  fi
fi

# 7. Refresh the Strategy & Needs Harsh daily digest.
if [ -f "$SVC/scripts/strategy_digest.py" ]; then
  run_step "strategy_digest" "$PY" scripts/strategy_digest.py --days 14 --out "$LOG_DIR/strategy-digest-latest.md"
fi

log "cycle complete"
