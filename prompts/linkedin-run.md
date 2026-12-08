# LinkedIn session (target: ~8-10 applications, human pace, ~50 min)

Read `AGENTS.md` first (hard rules, search policy, eligibility, dossier contract). Then
`docs/AGENT-PLAYBOOK.md` for Easy Apply iframe and connect-selector gotchas,
`docs/PERSONAL-ANSWERS.md` before filling any form field, and the newest
`SESSION-HANDOFF-*.md` for the browser and live state. The apply browser is Ego Lite
(start with `ego-browser skill`); if LinkedIn is not signed in there, use the job Chrome
profile from the README. Never sign in, enter a password or solve a captcha yourself: hand
off to Harsh. LinkedIn is a networking asset: human pace, natural pauses between actions,
nothing bulk.

Set one session label at the start: `LinkedIn <YYYY-MM-DD>`. Use it on every
dossier capture, artifact request, answer, and activity event.

1. Open linkedin.com/jobs (logged in via the persistent profile).
2. Search: "Software Engineer New Grad", "Backend Engineer", "Full Stack Engineer",
   "AI Engineer". Filters: Remote work type; location United States, then a second pass
   with no location. Date posted: past week, then past 24h. Prioritize Easy Apply +
   small companies.
   Skip what the `AGENTS.md` search policy skips (since 2026-12-07): hybrid and on site
   roles, roles hired only in Canada, senior and above, anything based in India,
   Canonical, and at YC companies anything but an entry level role that is remote
   anywhere or open to Canada (rule 9). YC roles are worked last: capture them, but do not
   apply in this session. Before
   applying, check the dossier store for the same company and role (rule 8).
3. Per listing: read the complete JD, score fit 1–10, capture the dossier per
   `AGENTS.md`, and keep the returned `id`. Generate the kit (including below-6
   listings, so a draft exists for later review) and any unusual-question answers
   per `AGENTS.md`. Pause on `needs_user_input`.
   - Fit below 6: retain for review per `AGENTS.md` rule 2, then next listing.
   - Fit 6+ Easy Apply: fill with verified facts. Upload `./resume.pdf` as-is
     unless the role truly requires a tailored PDF, and if it does, show Harsh
     the tailored resume itself before sending (`AGENTS.md`). Paste the dossier
     cover letter whenever one is asked for, no approval step. Submit, then mark
     the dossier applied and append the `applied` activity. The dossier store is the
     only log (rule 7); the Google Sheet is retired.
   - Fit 6+ external-redirect: if the external form is quick (Lever/Ashby style),
     complete it; if it's a Workday/Greenhouse marathon, set dossier
     `status=applying`, `next_action=Complete portal application`, append a
     `decision` activity, then move on.
4. Small startups (<50 people) with fit ≥ 8: open company page → People tab.
   Capture founders / founding-senior engineers / hiring manager: name, title,
   profile URL, one hook each (recent post or activity, check their last 2-3 posts).
   - Add each person through `POST /api/people` and append a dossier `research`
     activity.
   - Do NOT send connection requests in this session.
5. End: summary table + dossier-event count + portal queue.

Stop at 10 applications or 50 minutes.
