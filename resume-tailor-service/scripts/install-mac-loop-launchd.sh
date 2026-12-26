#!/usr/bin/env bash
# Render and install the 15-minute Mac autonomous loop LaunchAgent.
# Usage:
#   install-mac-loop-launchd.sh            # install and load
#   install-mac-loop-launchd.sh --check    # verify installed plist matches template
#   install-mac-loop-launchd.sh --uninstall
set -euo pipefail

SERVICE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO_ROOT="$(cd "$SERVICE_DIR/.." && pwd)"
LABEL="com.jobmachine.mac-loop"
TEMPLATE="$SERVICE_DIR/scripts/${LABEL}.plist.template"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
SCRIPT="$REPO_ROOT/scripts/mac-autonomous-loop.sh"
LOG="$REPO_ROOT/logs/mac-autonomous-loop.log"

case "${1:-}" in
  --check) MODE="check" ;;
  --uninstall) MODE="uninstall" ;;
  "") MODE="install" ;;
  *) echo "Unknown option: $1  (use --check or --uninstall)" >&2; exit 2 ;;
esac

if [ "$(uname -s)" != "Darwin" ]; then
  echo "launchd is macOS-only; nothing to do on $(uname -s)." >&2
  exit 0
fi

render() {
  REPO_ROOT="$REPO_ROOT" SCRIPT="$SCRIPT" LOG="$LOG" TEMPLATE="$TEMPLATE" python3 - <<'PY'
import os
from pathlib import Path

text = Path(os.environ["TEMPLATE"]).read_text(encoding="utf-8")
for k, v in {
    "@REPO_ROOT@": os.environ["REPO_ROOT"],
    "@SCRIPT@": os.environ["SCRIPT"],
    "@LOG@": os.environ["LOG"],
}.items():
    text = text.replace(k, v)
print(text, end="")
PY
}

if [ "$MODE" = "uninstall" ]; then
  launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
  rm -f "$PLIST"
  echo "uninstalled ${LABEL}"
  exit 0
fi

if [ "$MODE" = "check" ]; then
  if [ ! -f "$PLIST" ]; then
    echo "NOT INSTALLED: $PLIST"
    exit 1
  fi
  if render | diff -u "$PLIST" - >/dev/null; then
    echo "in sync: $PLIST matches $TEMPLATE"
    exit 0
  fi
  echo "DRIFT: installed plist differs from $TEMPLATE"
  render | diff -u "$PLIST" - || true
  exit 1
fi

chmod +x "$SCRIPT"
mkdir -p "$HOME/Library/LaunchAgents" "$REPO_ROOT/logs"
render > "$PLIST"
echo "wrote $PLIST"
launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
for _ in 1 2 3 4 5; do
  launchctl print "gui/$(id -u)/${LABEL}" >/dev/null 2>&1 || break
  sleep 0.5
done
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "loaded ${LABEL}, scheduled every 15 minutes (logs: $LOG)"
