---
description: List or read agent logs and the dashboard service log
argument-hint: tool=opencode job=<dossier id> show=1 n=60 dashboard=1
---

Show logs. `$ARGUMENTS` may carry `tool` (cursor, codex, opencode, antigravity, gemini), `job` (a dossier
id or prefix), `show` (read the Nth log in the list), `n` (lines, default 40), `dashboard=1` (the service
log instead).

1. With no `show`, run `cd resume-tailor-service && .venv/bin/python scripts/jm.py logs` with `--tool`
   and `--job` and list the newest logs.
2. With `show`, add `--show N -n <n>` to read one. With `dashboard=1`, use `--dashboard`.
3. Summarise what the log says in two or three lines: what the agent was doing, whether it finished, and
   any error such as `Invalid credential`, `Usage limit`, `Out of credits` or a stalled connection.

Never paste a whole log. To follow one live, tell Harsh to run
`.venv/bin/python scripts/jm.py logs --tool <tool> --show 1 --follow` in a terminal.
