# Job Machine handbook

A one page quick start for the person running the machine. The rules live in `AGENTS.md` and the
techniques in `docs/AGENT-PLAYBOOK.md`; this page only says what to type and where to look.

## Trigger work (slash commands, run inside Claude Code)

| Command | What it does |
|---|---|
| `/jm-brainstorm` | Plan only: capacity, what to push, the exact commands. Starts nothing. |
| `/jm-research` | Research the best discovered roles (workflow goal `research`). |
| `/jm-apply` | Prepare applications for ready roles. Fills the form, stops at handoff, never submits. |
| `/jm-outreach` | Draft founder or recruiter emails for roles with no contacts. Sends only after you approve the preview. |
| `/jm-status` | Workflows, agents, spend left, and what needs you. |
| `/jm-health` | Is the service on the latest code, the dashboard built, MCP and agents up? |
| `/jm-logs` | List or read agent and service logs. |
| `/jm-help` | This page. |

Variables for research, apply and outreach, written as `key=value`:

| Variable | Meaning | Example |
|---|---|---|
| `n` | how many dossiers | `n=10` |
| `tier` | A, A2, B or E (read from the dossier notes) | `tier=A` |
| `min_fit` | lowest fit score, default 7 | `min_fit=8` |
| `exclude` | agents to skip | `exclude=cursor,gemini` |
| `only` | use just these agents | `only=opencode` |
| `dry` | show the picks, start nothing | `dry=1` |

Agents are `cursor`, `codex`, `opencode`, `antigravity` and `gemini`. Example:
`/jm-apply n=5 tier=A exclude=cursor dry=1`.

The same thing from a terminal: `cd resume-tailor-service && .venv/bin/python scripts/jm.py --help`.

## Watch it

- **Dashboard:** `http://127.0.0.1:8420/`. The **Live** tab shows what each agent is doing, spend today
  and this week against budgets, recent events, and a **Needs action** panel for anything stuck.
- **Needs action** flags runs over 25 minutes, no log output for 10 minutes, queued over 30 minutes,
  blocked runs, and applications sitting in `applying` for over 24 hours.
- **Logs:** `logs/agents/<stamp>-<tool>-<task>-<dossier id>.log` for each run, `logs/dashboard.log` for
  the service. Use `/jm-logs`, or `scripts/jm.py logs --tool opencode --show 1 --follow`.
- **The record:** dossiers live in the service, read and written through the API only. Google Sheets is
  a compact log, not the record.

## Rules worth remembering

- One session per dossier. Never re-send an application: check for an `applied` event first.
- Submit is gated. Outreach stays draft only until you approve that exact preview.
- Personal answers come from `docs/PERSONAL-ANSWERS.md` (gitignored). A blank is a pause, never a guess.
- Captchas, logins and the final Submit on tricky forms stay with you.

## When something is wrong

| Symptom | Fix |
|---|---|
| Agent shows "Out of credits" or "Usage limit hit" | Add it to `exclude=`. Codex shows when it resets. |
| Workflows all fall through to the next agent | `Invalid credential` in the log. Check `OPENCODE_TIER` in `resume-tailor-service/.env`: `free` rotates five free models, `go` needs a valid paid key. |
| Dashboard shows old data or a missing feature | `/jm-health`. Restart with `launchctl kickstart -k gui/$(id -u)/com.jobmachine.dashboard`, rebuild with `cd resume-tailor-service/dashboard && npm run build`. |
| Blocked "dossier closed or already applied" | The role moved on. Nothing to retry. |
| Blocked "claim check" | Another session claimed the dossier. Wait, or retry once it has finished. |

More: `docs/MCP-AND-MAIL-SYNC.md` for the MCP tools and mail, `docs/ARCHITECTURE.md` for the design.
