# VPS setup: instructions for the agent doing it

You are setting up Job Machine on a Linux VPS. Read `AGENTS.md` first for the job
search rules; this file covers only the server. Work through the steps in order and
check each one before moving on. Ask Harsh only for the items marked **ASK HARSH**.

## What runs where

```
                 Tailscale (private, encrypted)
   Mac  ────────────────────────────────────────────►  VPS
   - browser: dashboard          http://<vps-ts-ip>:8420
   - mac_fill_worker.py (forms, PERSONAL-ANSWERS.md, resume)
   - MCP server for local agents

   VPS (docker compose, one stack):
   job-machine :8420  ── only port published, bound to the Tailscale IP
   postgres, crawl4ai, searxng ── internal docker network only, never published
```

- **The VPS is the brain:** dossier database, pipeline workers, reconciler, research.
- **The Mac fills forms.** Browser sessions, `docs/PERSONAL-ANSWERS.md` and form
  filling stay on the Mac. Never copy `docs/PERSONAL-ANSWERS.md` or any
  `SESSION-HANDOFF-*.md` to the VPS.
- **The Mac always calls the VPS, never the other way round.** The VPS needs no route
  to the Mac.
- **One live database.** Once the VPS holds the dossiers, the Mac service stays off.
  Two running copies would split the record.

## Exposure rules (do not change without Harsh)

1. Publish exactly one port: `8420`, bound to the VPS **Tailscale IP** through
   `JOB_MACHINE_BIND`. Never `0.0.0.0`, never the public IP.
2. Postgres, Crawl4AI and SearXNG get no `ports:` entry. They are reached only by
   service name inside the compose network.
3. `JOB_MACHINE_API_TOKEN` must be set. With it, every `/api/*` and `/tailor` call
   needs `Authorization: Bearer <token>`. `/health` and the dashboard page stay open so
   probes work.
4. The firewall allows SSH and Tailscale only. Do not open 80, 443 or 8420 publicly,
   and add no reverse proxy, domain or TLS certificate. Tailscale already encrypts the
   traffic.
5. Optional but recommended: in the Tailscale admin ACLs, allow only Harsh's Mac to
   reach `tag:jobmachine:8420`.

## 1. Server prerequisites

- Ubuntu 22.04 or 24.04, at least 2 vCPU, **4 GB RAM** (Crawl4AI alone is capped at
  1 GB) and 25 GB disk. The image is about 2.4 GB.
- Install Docker Engine with the compose plugin (the official docs.docker.com repo,
  not the distro `docker.io` package), then git:
  ```bash
  docker compose version   # must print v2.x
  ```
- Install Tailscale and join the tailnet. **ASK HARSH** to approve the login link.
  ```bash
  curl -fsSL https://tailscale.com/install.sh | sh
  sudo tailscale up --ssh
  tailscale ip -4          # this is <vps-ts-ip>
  ```
- Firewall:
  ```bash
  sudo ufw default deny incoming && sudo ufw default allow outgoing
  sudo ufw allow OpenSSH          # skip if Harsh uses Tailscale SSH only
  sudo ufw allow in on tailscale0
  sudo ufw enable
  ```
- Start Docker after Tailscale. Otherwise, after a reboot, the container can't bind the
  Tailscale IP and stays down:
  ```bash
  sudo mkdir -p /etc/systemd/system/docker.service.d
  printf '[Unit]\nAfter=tailscaled.service\nWants=tailscaled.service\n' | \
    sudo tee /etc/systemd/system/docker.service.d/after-tailscale.conf
  sudo systemctl daemon-reload
  ```

## 2. Clone and configure

```bash
git clone https://github.com/Harshksaw/job-machine.git ~/job-machine
cd ~/job-machine
cp resume-tailor-service/.env.vps.example resume-tailor-service/.env.vps
chmod 600 resume-tailor-service/.env.vps
```

Fill `resume-tailor-service/.env.vps`:

| Key | Value |
|---|---|
| `POSTGRES_PASSWORD`, `JOB_MACHINE_API_TOKEN`, `CRAWL4AI_API_TOKEN`, `SEARXNG_SECRET` | generate each with `openssl rand -hex 32` |
| `JOB_MACHINE_BIND` | the output of `tailscale ip -4` |
| `GEMINI_API_KEY` | **ASK HARSH** |
| `PIPELINE_WORKERS`, `RECONCILER_SECONDS` | leave at `0` for now |
| `GITHUB_TOKEN` | optional, leave blank |

Give Harsh `JOB_MACHINE_API_TOKEN` once, in the session only. Never commit `.env.vps`
(it is gitignored) and never paste its values anywhere else.

Every compose command needs both flags, or compose ignores `.env.vps`. Below, `jmc`
is short for this, run from `~/job-machine`:

```bash
docker compose --env-file resume-tailor-service/.env.vps -f docker-compose.vps.yml
```

Harsh can add `alias jmc='...'` to `~/.bashrc`. An agent should type the full command,
because an alias does not carry over between separate shell calls.

## 3. Move the database (Harsh runs the Mac side)

Do this in this order, so no dossier written in between is lost.

1. **On the Mac** (ASK HARSH to run it, or run it over Tailscale SSH if he allows it),
   stop the local service, then dump:
   ```bash
   launchctl bootout gui/$(id -u)/com.jobmachine.dashboard
   /opt/homebrew/opt/postgresql@16/bin/pg_dump -Fc --no-owner --no-acl -d jobmachine -f ~/jm.dump
   scp ~/jm.dump <vps-user>@<vps-ts-ip>:~/jm.dump
   ```
2. **On the VPS**, start Postgres only and restore:
   ```bash
   jmc up -d postgres
   jmc exec -T postgres pg_restore --no-owner --no-acl -U jobmachine -d jobmachine < ~/jm.dump
   jmc exec -T postgres psql -U jobmachine -d jobmachine -Atc "select count(*) from documents"
   ```
   The count must equal the Mac's
   (`psql -d jobmachine -Atc "select count(*) from documents"` on the Mac). Then
   `shred -u ~/jm.dump` on both machines, because the dump holds every dossier.

## 4. Start and verify

```bash
jmc up -d --build
jmc ps                                   # 4 services, all running
T="Authorization: Bearer <JOB_MACHINE_API_TOKEN>"; U=http://<vps-ts-ip>:8420
curl -s $U/health                                          # {"status":"ok"}
curl -s -o /dev/null -w '%{http_code}\n' $U/api/jobs       # 401 without the token
curl -s -H "$T" $U/api/jobs | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'
curl -s -H "$T" $U/api/pipeline/adapters                   # which models are healthy
curl -s -H "$T" -H 'X-Job-Machine: dashboard' -H 'Content-Type: application/json' \
  -d '{"dry_run":true}' $U/api/pipeline/reconciler/run     # what it would do; changes nothing
curl -s --max-time 5 http://<vps-public-ip>:8420/health    # must FAIL (not exposed)
```

The dossier count must match the Mac's. Report the dry run's actions to Harsh.

**Models on the VPS.** Gemini works with the key. `claude_haiku` shows healthy but
fails at run time, because the container has no Claude login and nothing keeps one
across rebuilds. Unless Harsh asks for Claude on the VPS, turn it off: in the dashboard
open Settings, untick `claude_haiku` in the Adapters list and save, or send
`PUT /api/pipeline/config` with it disabled. The review step still has an independent checker, because
`gemini_lite` and `gemini_flash` are separate adapters.

## 5. Connect the Mac

On the Mac, with Tailscale running and signed in to the same tailnet:

- **Dashboard:** open `http://<vps-ts-ip>:8420`, then paste the token in Settings
  (saved in that browser only).
- **Shell, fill worker and scripts.** Put these lines in `~/.jm-remote` and
  `chmod 600` it:
  ```bash
  export JOB_MACHINE_API=http://<vps-ts-ip>:8420
  export JOB_MACHINE_API_TOKEN=<token>
  ```
  Then:
  ```bash
  source ~/.jm-remote && cd ~/job-machine/resume-tailor-service
  .venv/bin/python scripts/mac_fill_worker.py --once --dry-run   # lists what it would fill
  ```
- **MCP for local agents:** start the agent from a shell that sourced `~/.jm-remote`.
  The MCP server reads the same two variables.
- Keep the Mac service off (`launchctl bootout` above) while the VPS is live.

## 6. Turn on automation (only when Harsh says so)

Run one dossier end to end first (`POST /api/pipeline/runs` with one `job_ids` entry, or
from the dashboard). Then set `PIPELINE_WORKERS=2` and `RECONCILER_SECONDS=300` in
`.env.vps` and run `jmc up -d`. Watch `jmc logs -f job-machine` through the first few
cycles.

## Operating

- **Update:** `git pull && jmc up -d --build`. Never push from the VPS.
- **Logs:** `jmc logs --tail 200 job-machine`.
- **Cron jobs** (watchdog, email autosend, discovery, morning report, backup) live in
  `deploy/vps/`; see its README. Logs: `/mnt/data/logs/job-machine/`.
- **Backup:** run nightly from cron, keep 14 days, and never put the dumps in the repo:
  ```bash
  jmc exec -T postgres pg_dump -Fc -U jobmachine jobmachine > ~/jm-backups/jm-$(date +%F).dump
  ```
- **Roll back to the Mac:** stop the VPS (`jmc stop job-machine`), dump it, restore
  into the Mac's `jobmachine`, then `launchctl bootstrap gui/$(id -u)
  ~/Library/LaunchAgents/com.jobmachine.dashboard.plist`.

## Hard limits for the agent

- **Never:** open a public port, change `JOB_MACHINE_BIND` to `0.0.0.0`, remove the
  token, or add a proxy or domain.
- **Never** commit, print or copy `.env.vps`, database dumps or anything from
  `docs/PERSONAL-ANSWERS.md`.
- **Never** turn on workers or the reconciler, send email, or submit applications
  unless Harsh says so. `AGENTS.md` rules apply here exactly as on the Mac.
- If a step fails, stop and report the exact output. Don't work around a failed
  database restore by starting with an empty database.
