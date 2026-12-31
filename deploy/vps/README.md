# VPS operations

Cron jobs that keep Job Machine running on the Oracle VPS. The repo lives at
`~/job-machine` (a link to `/mnt/data/projects/job-machine`). Install or update with:

```
cd ~/job-machine && git pull --ff-only && deploy/vps/install.sh
```

| Script | When (UTC) | What it does |
|---|---|---|
| `watchdog.sh` | every 5 min | Restarts a down container or a dead app, nudges a stalled reconciler |
| `email-autosend.sh` | every 5 min | Sends at most one Outbox draft that passes `scripts/email_autosend.py` checks |
| `overnight-discovery.sh` | every 45 min | Searches, research reconciler, outreach queue, apply sheets |
| `morning-report.sh` | 14:00 | Overnight report to `/srv/app/data/reports/` |
| `backup.sh` | 03:30 | Postgres dump to `/mnt/data/backups/job-machine/`, keeps 14 days |

- Shared setup is in `lib.sh`. The schedule is in `crontab`.
- **Logs:** `/mnt/data/logs/job-machine/<job>.log`, rotated weekly (`logrotate.conf`).
- **Stop email:** `touch ~/.jm-email-off`. Resume: `rm ~/.jm-email-off`.
- No secrets live here; scripts read the token from `resume-tailor-service/.env.vps` at run time.
