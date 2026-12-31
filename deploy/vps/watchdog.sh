#!/bin/bash
# Job Machine watchdog, run by cron every 5 minutes. Restarts a container that is down or
# unhealthy, restarts the app when /health stops answering, and nudges the reconciler when
# research has stalled. Logs to $JM_LOG_DIR/watchdog.log. Never submits, sends or edits dossiers.
. "$(dirname "$0")/lib.sh"
F="$JM_ENV"
wlog() { log watchdog "$@"; }
IP=$(grep -E "^JOB_MACHINE_BIND=" "$F" | cut -d= -f2)
TOKEN=$(grep -E "^JOB_MACHINE_API_TOKEN=" "$F" | cut -d= -f2-)
U="http://${IP:-127.0.0.1}:8420"
for s in postgres crawl4ai searxng job-machine; do
  st=$(dc ps --format "{{.Status}}" "$s" 2>/dev/null | head -1)
  if [ -z "$st" ] || echo "$st" | grep -qiE "exited|dead|unhealthy|restarting"; then
    wlog "service $s is \"${st:-missing}\", starting it"; dc up -d "$s" >/dev/null 2>&1
  fi
done
ok=0; for i in 1 2 3; do curl -fsS -m 10 "$U/health" >/dev/null 2>&1 && { ok=1; break; }; sleep 10; done
if [ $ok = 0 ]; then wlog "health failed 3 times, restarting job-machine"; dc restart job-machine >/dev/null 2>&1; exit 0; fi
# Research stalled: no live runs while the reconciler could start some. It runs itself every
# minute; this only covers a reconciler thread that died inside a live process.
A="Authorization: Bearer $TOKEN"
live=$(curl -fsS -m 20 -H "$A" "$U/api/pipeline/runs?status=running" 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); d=d.get(\"runs\",d) if isinstance(d,dict) else d; print(sum(1 for r in d if r.get(\"status\") in (\"running\",\"queued\")))" 2>/dev/null || echo 0)
if [ "${live:-0}" = 0 ]; then
  plan=$(curl -fsS -m 30 -X POST -H "$A" -H "X-Job-Machine: dashboard" -H "Content-Type: application/json" -d "{\"dry_run\":true}" "$U/api/pipeline/reconciler/run" 2>/dev/null | python3 -c "import json,sys; print(len(json.load(sys.stdin).get(\"actions\",[])))" 2>/dev/null || echo 0)
  if [ "${plan:-0}" != 0 ]; then
    wlog "idle with $plan reconciler actions pending, running the reconciler"
    curl -fsS -m 60 -X POST -H "$A" -H "X-Job-Machine: dashboard" -H "Content-Type: application/json" -d "{\"dry_run\":false}" "$U/api/pipeline/reconciler/run" >/dev/null 2>&1
  fi
fi
