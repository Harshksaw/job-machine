# Cursor parallel lanes (outreach, follow ups, research)

Paste ONE lane block into ONE Cursor agent. Run lanes in separate agents at the same time.
Every lane starts with the same preamble.

## Preamble (every lane)

Read `AGENTS.md` first, then `docs/AGENT-PLAYBOOK.md`. Personal answers live in
`docs/PERSONAL-ANSWERS.md`; a blank there is a pause, never an invention. Every claim about
Harsh traces to `resume-tailor-service/content/resume_bank.yaml`.

- **One session per dossier.** Before touching a dossier, `GET http://127.0.0.1:8420/api/workflows`
  and `GET /api/jobs/<id>`. If another worker has it queued, running or claimed, skip it. Claim a
  dossier by writing a dossier activity `Claimed by Cursor <lane> <date>` before you start.
- Other lanes run at the same moment. Stay inside your lane's list, and never edit a dossier
  another lane claimed.
- House style: no em dashes, no hyphenated words, casual and specific, never a buzzword.
- Sending needs approval. Outreach stays a draft until Harsh approves that exact preview.
  Email goes `preview_email` then `send_email` with the confirm token (see
  `docs/MCP-AND-MAIL-SYNC.md`). The send path already refuses sends closer than 10 minutes
  apart and past 15 per day, so never try to get around that.
- LinkedIn: human pace, 30 to 60 seconds between actions, at most 12 connection requests per
  session, notes at most 300 characters.
- Eligibility: remote only, open outside Canada (US, UK, Australia, Europe). Skip hybrid, on
  site, and Canada only roles. Junior to 2 years. YC companies are outreach only, never apply.
- Never re-send an application: check the dossier for an `applied` event first.
- Log everything on the dossier as an activity (`kind: outreach`, exact message text), and
  report in your final message: done, held for approval, skipped and why.

## Lane A: new outreach

`cd resume-tailor-service && .venv/bin/python scripts/jm.py outreach --n 8 --min-fit 8` lists
dossiers with no people attached. For each, find the right contact in its people and research
fields. If there is no real contact or email, say so and skip. Never guess an address.

Draft by who they are:
- Recruiter, talent or HR: open with their hook, one line of real relevant work from the resume
  bank, then name the role applied to.
- Engineer, founder or hiring manager: never mention the application or ask for a referral. Open
  with their hook, ask one real question about the problem the company works on, tie it to one
  real thing of Harsh's, stay general, no tech stack, never say student, new grad or job hunting.

Show ALL drafts in one batch (person, company, channel, draft) and stop. Save approved text to
the Person record only after Harsh says yes.

## Lane B: follow ups

From dossier activity timestamps, find outreach sent 5 or more days ago with no reply. Check
the mail results first (`GET /api/pipeline/mail/events`) so you never chase someone who
already answered. Draft a give not ask follow up: a real question about what they shipped
or write about. Never "just following up". Same batch, same approval, same logging.

## Lane C: research the queue

Take `discovered` dossiers that are remote in the US, UK, Australia or Europe and junior to 2
years, from `GET /api/jobs`. Skip any with an active workflow. For each: read the posting,
score fit 1 to 10 against the resume bank, write the brief, mark gaps honestly, and set the
tier. Below 6 stays active for review, never skipped or archived. Do not fill any form.

## Lane D: people mining (fit 8 or higher)

For dossiers at fit 8 or higher with no people, find founders, hiring managers and recruiters
(company page, YC profile, LinkedIn). Save each as a Person with title, source and a hook
taken from their own post or writing. Draft nothing. Lane A drafts from what you save.
