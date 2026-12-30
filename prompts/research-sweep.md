# Research sweep across job portals (Cursor or OpenCode)

Read `AGENTS.md` first (eligibility, claim rule) and the newest `SESSION-HANDOFF-*.md`.
This run **only researches**. It never applies, never sends outreach, and never writes
dossiers directly: every find goes to the research stage, and Harsh (or Claude) promotes
the good ones from the dashboard Search tab.

## Who we are looking for

Early career software engineer (about 2 years of professional work, degree completed in 2026):
backend and full stack, applied AI (RAG, agents, LLM integration), forward deployed and
platform roles. Full time. Read `resume-tailor-service/content/resume_bank.yaml` for the
real experience before judging fit.

Where to apply (see the AGENTS.md search policy, since 2026-12-07): remote roles only, outside
Canada. Skip hybrid and on site roles, and any role whose hiring location is only Canada; a
remote role open to the US or worldwide stays in. UK and Australia remote roles count only
when the posting allows hires outside that country (worldwide or the Americas). At YC companies
only entry level or up to 2 year roles that are remote anywhere or open to Canada, never
founding roles (AGENTS.md rule 9). Skip senior, staff, lead
and manager roles, and any role that explicitly asks for more than 3 years of experience
(Harsh, 2026-12-11). A level number alone does not rule a role out: SDE II and Software
Engineer II stay in unless the posting asks for more than 3 years.

## Where to look (no login needed unless noted)

| Portal | How |
|---|---|
| Ashby, Greenhouse, Lever boards | public posting APIs (see playbook "Fetching full JD text") |
| Himalayas, Remotive, Jobicy, Working Nomads, Remote OK | `uv run python scripts/remote_boards.py --out <file>` |
| Hacker News "Who is hiring" (current month) | Algolia API: `https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring` finds the thread, `https://hn.algolia.com/api/v1/items/<id>` returns every comment; keep REMOTE posts, and the poster is a hiring contact |
| We Work Remotely (added 2026-12-10) | RSS: `https://weworkremotely.com/categories/<cat>.rss` for `remote-full-stack-programming-jobs`, `remote-back-end-programming-jobs`, `remote-front-end-programming-jobs`, `remote-devops-sysadmin-jobs`. Items carry `region`, `country`, `expires_at`, `pubDate`. Skip expired, senior, and talent marketplace or contract listings (Lemon.io, Proxify, A.Team). Send the user agent `job-machine-remote-boards/1.0` and keep the link back to the listing |
| Workable job board (added 2026-12-10) | API: `https://jobs.workable.com/api/v1/jobs?query=<q>&workplace=remote`. Try `software engineer`, `junior software engineer`, `full stack developer`, `backend engineer`, `ai engineer`, `associate software engineer`. Fields: `title`, `company.title`, `location.countryName`, `created`, `url`. Most hits are limited to one non US country, so keep only United States, Canada plus US, or worldwide. The Workable `url` is the employer's own application form |
| YC Work at a Startup | public job pages; entry level, remote anywhere or open to Canada (AGENTS.md rule 9) |
| Wellfound | Ego Lite, Harsh is logged in; read only |
| Canada friendly and entry level boards (added 2026-12-10) | public pages, read only: Built In remote entry level (`builtin.com/jobs/remote/dev-engineering/entry-level`), letsworkremotely (employers tick open to Canadians), DailyRemote, NoDesk, RemoteLeaf, Jobgether. Crossover is a long proctored test, so skip it unless Harsh asks. Their feeds are untested; if a page needs a login or blocks, note it and move on |

## How to stage a find

```
POST http://127.0.0.1:8420/api/research
X-Job-Machine: dashboard
Content-Type: application/json
{
  "company": "...", "role": "...", "url": "<employer ATS url when you can find it>",
  "source": "Cursor sweep: <portal>", "location": "...",
  "remote_scope": "<where remote hires may live, as written>",
  "open_to_canada": true|false|null,
  "visa": "<sponsorship text if any>", "salary": "...", "posted": "YYYY-MM-DD",
  "jd_text": "<full description>", "notes": "<one line why it fits>",
  "preset": "portal-sweep"
}
```

The endpoint dedupes on url and reports `tracked_dossier` when a dossier already exists;
skip those. Prefer the employer's own ATS url over an aggregator url.

## Connect pass (added 2026-12-10)

After staging, switch roles: you are now the connection agent for the best finds. Take at
most 10 staged items, strongest fit first, small startups before big companies, and for each
company build the people Harsh should know. Nothing is sent.

1. **Skip the company** if any dossier for it has an `applied` or `email_sent` event (a Classic
   email application was missed once because only `applied` was checked), if its name is
   Canonical or micro1, or if its job page asks candidates not to contact staff or not to use
   automated tools (Grist does). Record the reason in the item notes and move on.
2. **Find up to 4 real people:** 1 recruiter, talent or HR contact, plus 3 engineers, founders
   or hiring managers closest to the role (for a Hacker News post, the person who posted it).
   Use web search, the company site, GitHub, engineering writing and Harsh's own Ego Lite in
   your own named TaskSpace for LinkedIn lookup (`ego-browser skill` first): read only, human
   pace, never click Connect or Message, close only your own spaces. Record a `linkedin_url`
   only if you actually saw that exact URL. Never guess one.
3. **Give each person a real hook:** something specific they posted, wrote, shipped or committed,
   with the source link in `notes`. No hook, no draft.
4. **Save each person** with `POST /api/people` (check `GET /api/people` first so nobody is
   duplicated): `{name, title, company, role, job_id: "", linkedin_url, links, status:
   "to-reach", hook, message, notes}`. Put the staged item url in `notes` so the person can be
   attached to the dossier when the item is promoted.
5. **Draft the note** (LinkedIn connection note, 300 characters at most) exactly per
   `prompts/outreach-run.md` step 2 and AGENTS.md rule 3. Recruiter or HR: their hook, one real
   project line from the resume bank, then name the role, and mark it "send only after Harsh
   applies". Everyone else: never mention an application or ask for a referral, their hook,
   then one genuine product question tied to one real thing of Harsh's, described generally.
   No tech stack, no student or job hunting framing, no flattery filler. Run
   `.agents/skills/avoiding-ai-writing-tells/scripts/check.py` on every draft until clean.
6. **Stagger it:** more than 3 people at one company in one week looks odd, so mark the rest
   `queued`, not `to-reach`.

## Finish

Stop at 40 staged items, 10 companies in the connect pass, or 90 minutes, whichever comes
first. Never send, connect, message or submit anything. End with two tables.
Portals: portal | found | staged | skipped (already tracked, ineligible, senior).
Connections: company | role | people saved | recruiter found | drafts that passed the check |
skipped and why. No em dashes or hyphenated compounds in notes.
