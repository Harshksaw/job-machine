---
name: "source-command-jm-health"
description: "Check that the service runs the latest code, the dashboard is built, MCP and agents are up"
---

# source-command-jm-health

Use this skill when the user asks to run the migrated source command `jm-health`.

## Command Template

Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py health`. It checks that the dashboard
answers, the service loaded the latest Python, the git tree is clean, the dashboard bundle is newer than
its source, the `job-machine` MCP is registered and answering, and every agent CLI is installed and not
blocked.

For each `FIX` line, say what is wrong and the one command that fixes it:
- Service older than its code: `launchctl kickstart -k gui/$(id -u)/com.jobmachine.dashboard`.
- Bundle older than source: `cd resume-tailor-service/dashboard && npm run build`.
- Uncommitted files: list them, and commit only if Harsh asks.
- MCP not registered: it belongs in `.mcp.json` and loads on the next Codex start.
- An agent out of credits or at its limit: say when it resets and suggest `exclude=` for that agent.

Do not apply a fix that restarts the service while workflows are running without telling Harsh.
