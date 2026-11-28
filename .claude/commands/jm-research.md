---
description: Start research workflows on the best discovered dossiers
argument-hint: n=10 tier=A min_fit=7 exclude=cursor,gemini only=opencode dry=1
---

Start the research lane. `$ARGUMENTS` holds optional `key=value` variables:
`n` (how many, default 5), `tier` (A, A2, B or E), `min_fit` (default 7), `exclude` (agents to skip),
`only` (use just these agents), `dry=1` (show the picks, start nothing).

1. Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py status` and read the agents block.
   If an agent shows "Out of credits" or "Usage limit hit", add it to `exclude` and say so.
2. Run `.venv/bin/python scripts/jm.py research` with the variables mapped to flags
   (`--n`, `--tier`, `--min-fit`, `--exclude`, `--only`, `--dry`). Run it from `resume-tailor-service`.
3. Report what started: company, role, fit, tier, workflow id, and which agents are excluded.
4. Tell Harsh where to watch: the Live tab on the dashboard, or `/jm-status`.

Rules: read `AGENTS.md` first. Research never submits or sends anything. Skip any dossier another session
has claimed. Do not start more than the picker returns.
