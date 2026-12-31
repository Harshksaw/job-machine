#!/bin/bash
# One time (and after editing crontab or logrotate.conf): install the VPS cron jobs.
# Run on the VPS: ~/job-machine/deploy/vps/install.sh
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
logs=/mnt/data/logs/job-machine
chmod +x "$here"/*.sh
mkdir -p "$logs"
# Carry over logs written by the old loose scripts in $HOME.
for n in email-autosend overnight-discovery watchdog morning-report; do
  [ -f "$HOME/jm-$n.log" ] && { cat "$HOME/jm-$n.log" >> "$logs/$n.log"; rm "$HOME/jm-$n.log"; }
done
[ -f /mnt/data/backups/job-machine/backup.log ] && { cat /mnt/data/backups/job-machine/backup.log >> "$logs/backup.log"; rm /mnt/data/backups/job-machine/backup.log; }
sudo install -m 644 "$here/logrotate.conf" /etc/logrotate.d/job-machine
crontab "$here/crontab"
echo "installed: $(crontab -l | grep -c "^[^#].*\$JM/") cron jobs, logs in $logs"
