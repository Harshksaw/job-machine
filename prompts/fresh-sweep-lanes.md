# Fresh research sweep, split into lanes (cheap agents in parallel)

Paste ONE lane into ONE agent (Haiku, Cursor or Gemini). Lanes run at the same time and never
touch each other's portals. `prompts/research-sweep.md` owns who we look for, the portal
mechanics and the staging call; this file only splits the portals and sets the limits.

## Preamble (every lane)

Read `AGENTS.md` first, then `prompts/research-sweep.md` and the playbook section "Fetching
full JD text without a browser". This run only researches. It never applies, never sends or
drafts outreach, never creates dossiers and never writes to a dossier. Every find goes through
`POST http://127.0.0.1:8420/api/research` (header `X-Job-Machine: dashboard`, `preset`
`portal-sweep`), and Harsh promotes the good ones later.

Keep a role only when all of these hold:
- Remote. Skip hybrid and on site.
- Hiring location is not Canada only. The US, worldwide, or several countries is fine.
- Not based in India, even when another region is also listed.
- Not senior, staff, principal, lead or manager, and the posting does not ask for more than 3
  years of experience.
- Not Canonical or micro1. Skip staffing firms, talent marketplaces and AI trainer gigs.
- Posted in the last 30 days when a date exists.
- At a YC company: entry level only, remote anywhere or open to Canada.

Fetch the full description, never a snippet. Prefer the employer's own ATS url. Leave a field
empty when the posting does not say; never invent one. Set `source` to `<Agent> sweep: <portal>`.
The endpoint dedupes on url and returns `tracked_dossier` when a dossier exists: skip those.
Stop at 30 staged items or 40 minutes. Notes use no em dashes and no hyphenated words. End
with one table: portal | looked at | staged | skipped (tracked, ineligible, senior, Canada
only), and name any portal that blocked you.

## Lane 1: feeds with public APIs

Hacker News "Who is hiring" for the current month, We Work Remotely RSS (full stack, back end,
devops categories) and the Workable job board API. Exact urls and queries are in the portal
table of `prompts/research-sweep.md`. For Workable keep only United States, worldwide, or
several countries that include the US.

## Lane 2: Canada friendly and entry level boards

Built In remote entry level, letsworkremotely, DailyRemote, NoDesk, RemoteLeaf and Jobgether.
Public pages, read only. Skip Crossover. If a page needs a login or blocks you, note it and move
on. Click through each listing to the employer's own page for the full text.

## Lane 3: Wellfound and YC, no browser

Wellfound search pages list roles in `__NEXT_DATA__` (title, `liveStartAt`, locations); the full
text is in each detail page's `ld+json` JobPosting block, and `atsSource` is only a name, so the
Wellfound url is the one to stage. Search remote software engineer, backend, full stack and AI
engineer. YC Work at a Startup public pages need browser style headers (playbook, "Fetching
full JD text"): entry level only, remote anywhere or open to Canada, never founding, senior or
lead roles. Check the research store for the url before you post, so you do not stage a role
that already has a dossier.

## Lane 4: LinkedIn guest search, no login

Use the unauthenticated guest endpoints, no browser:
`https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=<q>&location=Worldwide&f_WT=2&f_E=1%2C2&start=0`
(f_WT=2 is remote, f_E=1,2 is internship and entry level; also try f_E=3 for associate), and the
detail at `https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/<jobId>`. Queries: software
engineer, backend engineer, full stack engineer, ai engineer, forward deployed engineer.
Redirects can return the wrong posting, so confirm the company and title on the detail page
match. Known from the 2026-12-15 run: `f_WT=2` is not enforced, so most cards are on site or
hybrid and the yield is low (0 of 50 staged); read the detail text for "remote" before staging.
Expect 429 with a JavaScript challenge page after a few detail calls; stop and report rather than
push harder. Use the employer's own apply url when the posting links to it. One request every 2
seconds.

## Lane 5: ATS boards beyond the watchlist

`resume-tailor-service/content/ats_watchlist.yaml` polls only a short list of companies. Find more
remote startups hiring early career engineers by searching the web for public boards, for example
`site:jobs.ashbyhq.com remote software engineer`, `site:boards.greenhouse.io remote junior
software engineer`, `site:jobs.lever.co remote backend engineer`, plus the words new grad, junior,
associate, AI engineer and forward deployed. Read each posting through its public API (playbook
"Fetching full JD text without a browser"), not by scraping the page. Prefer small startups over
big companies. Never stage a company you cannot confirm is currently hiring that exact role.

## Lane 6: connect pass (browser, one agent at a time)

After lanes 1 to 4 finish, take the 10 strongest staged items and run the "Connect pass" of
`prompts/research-sweep.md` exactly. It needs Ego Lite read only in your own named TaskSpace, so
only one agent runs it. Nothing is sent.
