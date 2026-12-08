# Outreach backlog run: reach everyone still pending in the People store

Goal: work through every Person still pending in the People store (status `approved`,
`queued` or `to-reach`), one batch per session, until none is left. Nothing goes out
without Harsh's yes on the exact text (`AGENTS.md` rule 3). This brief adds the backlog
plan; it does not repeat the message recipe.

Read first:
- `AGENTS.md`: rules 3, 5, 7 and 9, and the search policy (Canonical and micro1 are
  skipped).
- `prompts/outreach-run.md` step 2: the message recipe (recruiter vs everyone else, hooks,
  no tech stack, no student framing, no em-dashes). Follow it exactly. Its Google Sheet
  webhook lines are retired (rule 7): log to the dossier store only.
- `docs/AGENT-PLAYBOOK.md`: LinkedIn connect-with-note selectors, the 300 character note
  cap, "Outreach send workflow".
- `docs/MCP-AND-MAIL-SYNC.md`: email preview and send.
- The newest `SESSION-HANDOFF-*.md`: which browser to use and the live state.

Session label: `Outreach <YYYY-MM-DD>` on every Person update and dossier event.

## 1. Build the queue

- `GET /api/people`; keep status `approved`, `queued` and `to-reach`. For each, read
  `GET /api/jobs/<job_id>` for company context, fit and status.
- Drop people whose dossier is `rejected`, `archived` or `skipped`, anyone at Canonical or
  micro1, and anyone already contacted (a `sent` or `replied` record for the same person,
  or an `outreach` activity naming them). The same person on several dossiers is reached
  once and logged on each dossier.
- Order:
  1. `approved` but unsent.
  2. Recruiters and talent people at companies with an application `applying` or
     `applied` in the last 21 days.
  3. Founders of YC companies (rule 9).
  4. Everyone else on dossiers with fit 8 or higher.
  5. The rest by dossier fit, newest dossier first.
- Print the count per bucket before drafting.

## 2. Pick the channel

- **LinkedIn** when the Person has a profile URL: a connection note of 300 characters or
  less. Cap: 12 connection requests per session (rule 3). If you are already connected,
  send a short message instead, with the same rules.
- **Email** only when a work address is publicly listed (company site, their own page, a
  public post). Record the address and where you found it in the Person's notes. Never
  guess or pattern-generate an address. Send with `preview_email`, show Harsh the
  preview, and call `send_email` with its confirm token only after his yes. Keep the
  subject short and specific and the body to 4 to 6 sentences, with the same content rules
  as a note.
- **Neither**: leave the Person `to-reach` with the note "no channel".

## 3. Draft

- Reuse `Person.message` when it still passes every rule in `outreach-run.md` step 2 and
  fits the person's current role; otherwise rewrite it. Hooks come from their own writing
  (`Person.hook`, their recent posts); never invent one. Facts about Harsh come only from
  `resume-tailor-service/content/resume_bank.yaml`.
- Only an explicit recruiter, talent or HR title gets the applied-to role line. Everyone
  else never hears about an application. An ambiguous title counts as non-recruiter.
- Save each draft on the Person (`PUT /api/people/<id>`, field `message`) before you show
  the batch.
- Check every draft: 300 characters or less for a note, no em-dashes, no stack names, no
  student, new grad or job hunting framing, and a non-recruiter note ends on the question.

## 4. Approval

- Show one batch as a table: # | person | title | company | channel | draft | hook used. Up
  to 12 LinkedIn items plus any emails.
- Wait for Harsh's explicit approval of each item, or "approve all" in his own words.
  Apply his edits exactly. Anything not approved stays unsent.
- Set approved items to `approved` with the final text saved.

## 5. Send (approved items only)

- LinkedIn: one browser space for the session, human pace (30 to 60 seconds apart,
  glance at the profile first). Stop at 12 connection requests. Stop and hand off to
  Harsh on any captcha, login wall or weekly limit warning.
- Email: `send_email` with the token from that exact preview.
- After each send: set the Person to `sent` with the exact text, and append a dossier
  `outreach` activity (title "Outreach sent: <name>", detail = channel, exact text,
  session). Never leave a send only in chat (rule 7).

## 6. Beyond the cap

- Approved but unsent because of the cap: stays `approved`, first in the next session.
- Drafted but not shown: set to `queued` and append a dossier activity "Outreach queued".

## 7. Follow-ups

- Outreach sent 5 or more days ago without a reply gets one follow-up, give-not-ask
  (`outreach-run.md` step 5), in the same approval batch. Never a second one.

## 8. End of session

- Table: sent (LinkedIn and email), approved and waiting, queued, follow-ups, and replies
  seen (list them, don't answer).
- What is left per bucket, and how many sessions remain at 12 LinkedIn requests each.
- Append the summary to the newest `SESSION-HANDOFF-*.md`.

## How to run it

- Claude Code: `cd ~/job-machine && claude`, then say "Read AGENTS.md and
  prompts/outreach-backlog.md, then run one outreach session."
- Cursor, interactive so Harsh can approve the batch: `cd ~/job-machine && cursor-agent`,
  then paste the same sentence.
- Cursor drafts only, no sending: from `resume-tailor-service`,
  `.venv/bin/python scripts/cursor_queue.py run outreach`.
