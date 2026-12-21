# Outreach session (Wednesdays, send cap in AGENTS.md rule 3)

Read `AGENTS.md` first (hard rules, dossier + sheet contracts). Then
`docs/AGENT-PLAYBOOK.md` for LinkedIn connect-with-note selectors and the 300-char
note cap. Use playwright mcp. This session sends nothing without approval
(`AGENTS.md` rule 3).

**Who to connect with (Harsh, 2026-12-13):** target software engineers and engineering
managers on the team the role sits in, two per company, not the CEO or a founder by
default. Founders only when the company is too small to have named engineers, or for the
poster of a Hacker News hiring post.

**Where to spend outreach (Harsh, 2026-12-14):** small startups first, mostly YC and Wellfound
companies and people who posted the role themselves. Do not message the cofounders or
executives of well known or large companies (ElevenLabs is the example): they get a flood of
notes and the reply rate is very low. For those companies, apply through the form and skip
outreach unless a named engineer on the team is the contact. When ranking the queue, put small
startup dossiers and posters of a job post ahead of everything else, and drop founder drafts
for companies with more than a few dozen staff.

**When to use InMail credits:** Check the actual plan, remaining credits, and next
renewal or expiry before picking the send channel. Use a regular message for an
existing connection or a connection note when that route makes sense. Consider
InMail when the balance is near the plan's rollover cap and the next renewal
would add fewer credits, or when credits are due to expire. On Premium Career,
the 15-credit cap and 5-credit monthly allotment mean that a balance above 10
before renewal would leave some of the next allotment unused.

- First pick live roles scored 8 or higher at small companies where the employer
  can hire someone working remotely from Kelowna. Prefer the job poster, hiring
  manager, or recruiter assigned to the role. For US, UK, and Australian roles,
  check the actual hiring location separately from the company's location.
- A strong match with unclear hiring scope can qualify if the contact can answer
  whether the role is open to someone working from BC. Consider a 6 or 7 only
  when credits would otherwise go unused, the role is live, there is a specific
  match in the resume bank, and the contact owns the opening. Pull those dossiers
  explicitly for this exception to the usual 8+ queue.
- Check the Person record and dossier activity before drafting to avoid a repeat
  message. Include the InMail draft, contact, and reason for spending a credit
  in the approval batch. Log an approved send as `outreach` with channel `InMail`
  and the exact message. Track InMail separately from connection requests.

1. Open `http://127.0.0.1:8420/` -> Dossiers + People (or read
   `GET /api/jobs` and `GET /api/people`). Build the queue from active dossiers
   with fit ≥ 8 and people in `to-reach`/`queued`, newest first. Use the Sheet
   only as a compatibility cross-check. Set session=`Outreach <YYYY-MM-DD>`.
2. For each person (cap the send list per `AGENTS.md` rule 3): draft a LinkedIn
   connection note, ≤ 300 chars. Every note, for every title, says why I am
   writing (Harsh, 2026-12-14): I am asking about the open role and whether it is
   remote. Shape: "Hi <first name>, I'm interested in the <exact role> role at
   <company>. Is it open to remote hires?", then one line of what I build, in
   general terms and true to `resume-tailor-service/content/resume_bank.yaml`,
   then an offer to share my resume. Never ask for a referral. A short hook of
   theirs is optional and only if it fits in the limit. Recruiter / talent / HR
   and engineer / founder / manager notes all follow this shape.
   - **No tech stack in the message.** Do not name languages, frameworks,
     databases, or model names on either side. The exception is a single
     genuinely impactful detail I actually verified from their post or their
     engineering writing, and that I have real matching work for. Absent that,
     stay generic.
   - **Never mention that I am a student, a new grad, graduating, or looking.**
     No "final-year", no "about to graduate", no "breaking into", no "recent
     grad reaching out". Status is not the story and it reframes everything
     after it as a favour request. I am someone who builds things, writing to
     someone who builds things. Present tense, what I am working on now.
   - **The message is about the work and the question, not about me.** Roughly:
     their hook, the question, one line of mine that earns the question. If a
     sentence is about my situation rather than the work, cut it.
   - **Both:** no em-dashes, ever (`AGENTS.md` working style). No flattery
     filler, no "passionate", no "I'd love to", no "just wanted to reach out",
     no compliment openers. Read like one engineer to another.
   - The role named must be the exact role on the dossier, never a guess. If the
     dossier has no role or the role was skipped, do not send.
3. Show ALL drafts in one batch: person | company | draft. Wait for approval/edits.
4. After approval: save the approved text on the Person record, then send each
   request at human pace (30-60s apart, browse the profile briefly first). Use the
   job profile on CDP 9223 with `new_tab(profile_url)` per send (background tab,
   close only that tab after verify). Regular Chrome cannot serve CDP on Chrome
   136+, see `AGENTS.md`. Tab etiquette: `docs/AGENT-PLAYBOOK.md` "Outreach send
   workflow" and "Regular Chrome: do not disturb existing tabs".
   Update the Person to `sent`; append an `outreach` activity with the exact
   message to the matching dossier; then log status=outreach-sent using the
   webhook in `AGENTS.md`.
5. Follow-ups: use dossier activity timestamps to find outreach sent 5+ days
   ago without a reply: draft a follow-up message (give-not-ask: a genuine
   technical question about their stack or a comment on something new they
   shipped; NEVER "just following up"). Same approval batch, same logging.
6. Anyone beyond the send cap: update Person=`queued`, append a dossier activity,
   and log status=outreach-queued using the webhook in `AGENTS.md` for next week.
7. End: summary of sent, queued, follow-ups, dossier-event count, Sheet-row
   count, and anything that looked like a reply in my LinkedIn inbox (list it,
   don't respond).
