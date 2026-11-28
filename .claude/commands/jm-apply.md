---
description: Prepare applications for ready dossiers (fills the form, stops at handoff for review)
argument-hint: n=5 tier=A min_fit=7 exclude=cursor,gemini only=opencode dry=1
---

Start the apply lane. This runs the `prepare` goal: research, then form filling, ending at a handoff
for Harsh. It never presses Submit. `$ARGUMENTS` holds optional `key=value` variables:
`n` (default 5), `tier`, `min_fit` (default 7), `exclude`, `only`, `dry=1`.

1. Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py status`. Add any agent that is
   out of credits or at its usage limit to `exclude` and say so. If any blocked workflow needs a
   decision from Harsh (for example conflicting work authorization), name it and do not retry it.
2. Run `.venv/bin/python scripts/jm.py apply` with the variables mapped to flags. Use `--dry` first when
   `n` is above 5.
3. Report what started and the workflow ids. Remind Harsh that captchas, logins and the final Submit
   stay with him, and that auto submit is gated.

Rules: read `AGENTS.md` first. One session per dossier: the picker skips anything already queued or
running. Never re-send an application; check the dossier for an `applied` event before any submit.
Personal answers come from `docs/PERSONAL-ANSWERS.md`. A blank there is a pause, never an invention.
