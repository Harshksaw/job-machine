---
description: Plan the next push across research, apply and outreach without starting anything
argument-hint: focus=remote-ca exclude=cursor
---

Plan only. Do not start workflows or send anything. `$ARGUMENTS` may carry `focus` (a theme such as a
tier or region) and `exclude` (agents to leave out).

1. Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py status` and `scripts/jm.py health`.
2. Run the dry picks: `scripts/jm.py research --dry`, `scripts/jm.py apply --dry`,
   `scripts/jm.py outreach --dry`, each with `--n 10`.
3. Propose a plan in this shape, short and concrete:
   - **Capacity now:** which agents work, which are down, and spend left today and this week.
   - **Push:** the roles to research, prepare and reach out to first, with one line of why each.
   - **Hold:** anything blocked or needing Harsh (captchas, logins, authorization answers).
   - **Commands:** the exact `/jm-research`, `/jm-apply` and `/jm-outreach` lines to run, with variables.
4. Stop and wait for Harsh to say go. Then run the commands you proposed, unchanged unless he edits them.
