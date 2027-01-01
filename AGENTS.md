# Job Machine: canonical agent brief

**Every agent working in this repo reads this file first.** Claude Code, Cursor,
Antigravity, and any other assistant. The tool-specific files (`CLAUDE.md`,
`.cursor/rules/job-machine.mdc`, `.agent/rules/job-machine.md`) are thin pointers to this
one and hold no rules of their own.

This repo runs Harsh Saw's job search: discover listings, score fit, build an
evidence-backed application kit, apply, mine people, log everything. The service is a
single FastAPI app on `http://127.0.0.1:8420/` (dashboard + tailor + jobs API). For how
it is built, read `docs/ARCHITECTURE.md`.

---

## Where each fact lives

One file owns each kind of fact. Never restate a fact from another file; link to it. If
two files disagree, the owning file below wins.

| You need | Read | Public? |
|---|---|---|
| Hard rules, eligibility, dossier + sheet contracts | this file (`AGENTS.md`) | yes, committed |
| Claude Code specifics: private memory dir, headless `claude -p` flags | `CLAUDE.md` | yes, committed |
| Harsh's roles, bullets, skills, education, projects, and targeting preferences (`profile_facts`) | `resume-tailor-service/content/resume_bank.yaml` | yes, committed |
| Personal answers: address, salary numbers, exact work status, DOB, French, start date | `docs/PERSONAL-ANSWERS.md` | **no, gitignored** |
| Operating techniques, ATS JD fetches, per-site gotchas, known-broken lanes | `docs/AGENT-PLAYBOOK.md` | yes, committed |
| Dashboard (system of record: Inbox + dossiers) | `http://127.0.0.1:8420/` | local only |
| Live queue state: applied, blocked, in flight | newest `SESSION-HANDOFF-*.md` (current: `SESSION-HANDOFF-2026-11-26.md`) | **no, gitignored** |
| Browser profile setup and CDP wiring | `docs/BROWSER_PROFILE.md` | yes, committed |
| Service internals, endpoints, persistence | `docs/ARCHITECTURE.md`, `resume-tailor-service/README.md` | yes, committed |
| Agent orchestrator pipeline: enqueue, retry, schedules, workers | `docs/AGENT-PLAYBOOK.md` "Agent orchestrator pipeline" | yes, committed |
| MCP server tools and Gmail mail sync | `docs/MCP-AND-MAIL-SYNC.md` | yes, committed |
| VPS setup, network exposure (Tailscale only), Mac to VPS wiring | `docs/VPS-SETUP.md` | yes, committed |
| Writing that must not read as AI: tells to avoid, plus a checker | `.agents/skills/avoiding-ai-writing-tells/SKILL.md` | yes, committed |

**The resume bank is the only description of Harsh's experience.** This file deliberately
does not summarize his work history, stack, or accomplishments. A prose copy here would
drift from the bank, and the bank is what the kit generator validates every claim
against. Read `resume_bank.yaml` when you need to know what he has actually done.

**Contact and links** (the bank's `contact` block is authoritative):
mister.harshkumar@gmail.com | +1 (778) 583-2260 | linkedin.com/in/harsh-kumar-s-32727b247 |
github.com/Harshksaw | harshsaw.me. Resume to upload: `./resume.pdf`, as-is, for every
upload field.

**The `origin` remote is PUBLIC** (github.com/Harshksaw/job-machine). Never commit
`docs/PERSONAL-ANSWERS.md` or `SESSION-HANDOFF-*.md`; both are gitignored. Never paste a
street address, DOB, salary figure, or ATS confirmation code into a committed file.

---

## Hard rules

1. NEVER fabricate experience, skills, dates, or numbers. Every claim traces to
   `resume-tailor-service/content/resume_bank.yaml`.
2. Fit score 1-10 before any apply. Below 6 = retain for review: keep the dossier active,
   save the reason/gaps, and never mark it skipped or archive it automatically. Harsh may
   improve or reconsider it later. 8+ = people-mining eligible.
3. LinkedIn: human pace only. Max 12 connection requests per session. Every outreach
   message shown to Harsh for approval BEFORE sending. No exceptions. **Every outreach
   message says why he is writing (Harsh, 2026-12-14): he is asking about the open role at
   their company and whether it is remote.** The old rule that engineers and founders never
   hear about the role is retired: a note with only a clever question left people unsure why
   he wrote. Name the role, ask if it is open to remote hires, add one line of what he
   builds, in general terms, and offer his resume. Never ask for a referral. **No tech stack
   in an outreach message**, no languages, frameworks, databases, or model names. **No
   student, new-grad, graduating, or "looking for work" framing**: he writes as someone who
   builds things, present tense. No em-dashes, no hyphenated words. Recruiter, engineer and
   founder notes all follow this shape. The full recipe is step 2 of
   `prompts/outreach-run.md`.
   **Paced sending (Harsh, 2026-12-26):** a LinkedIn note Harsh approved (Person status
   `approved`) may be sent by `resume-tailor-service/scripts/outreach_send.py` from the Mac
   loop, one per cycle, in send hours, after a random gap, with daily and weekly caps. It
   sends the approved text unchanged; editing an approved note puts it back to `queued`.
   No other agent sends LinkedIn notes on its own. Details: AGENT-PLAYBOOK "Paced outreach
   sender".
4. Wellfound note field, which is part of the application itself, so naming the role is
   fine here = custom per company: their product/mission hook, then one relevant real
   project of his, then a genuine close. 3-4 sentences. No "I'm passionate about." Same
   generality rule as rule 3: describe his work as the kind of system it is, not a stack
   list, and no em-dashes.
5. Pause and ask Harsh only for: any dossier answer marked `needs_user_input`, ambiguous
   sponsorship wording, unusual questions the validated answer flow cannot resolve,
   salary questions, or anything requiring a judgment call about him. **A cover letter is
   never on this list.** The generated cover letter goes into the form without review, so
   do not stop to show it or ask. A tailored resume is the one document he must see before
   it is sent.
6. One-line summary per company as you go. Otherwise do not ask permission between
   listings.
7. Never leave a browser action only in chat. The dossier event must be written before
   moving to the next listing. The dossier store is the only log; do not write to the Google
   Sheet (retired 2026-11-27).
8. Never re-send an application. Before every submit, check the dossier store for the same
   company+role already at `applied` and stop if one exists. This is a hard gate, not a
   printed warning. See the dedupe section of `docs/AGENT-PLAYBOOK.md` for how to match.
   **One application per company (Harsh, 2026-12-12):** if any dossier for the company is
   `applied` or `interview`, do not research, fill or submit another role there (GitLab was
   the example). Skip it with that reason. This limits applications, not outreach.
9. **YC / Work at a Startup: entry level roles only, plus founder outreach (Harsh, 2026-12-08).**
   YC caps applications each month, so apply only to roles that ask for 0 to 2 years (new
   grad, entry level, or a minimum of 2 years or less), and never to founding engineer,
   founder, senior, staff or lead roles. The role must also be remote anywhere or open to
   hires in Canada; a US only remote role is a skip at YC. Work YC applications last, after
   every other eligible application, and spend the cap on the most realistic roles; when
   the level is unclear, ask Harsh (rule 5). Founder outreach continues exactly like rule 3:
   find the founder(s) (YC profile or LinkedIn), human-pace only, every message shown to
   Harsh for approval before sending, no tech-stack detail, no student/new-grad/job-hunting
   framing, no em-dashes. If the outreach channel is LinkedIn, it counts against the same
   12-connection-request/session cap as any other LinkedIn outreach; if it's YC's own
   messaging, apply the same approval gate and message-content rules but track it as its
   own count. Log the apply and the outreach as separate dossier events (`kind: applied`
   and `kind: outreach`), same as any other source.

**How rule 5 interacts with not blocking:** "pause and ask" means queue it visibly and
keep working on everything else, not halt the session. Put the exact question or draft in
an "awaiting your approval" list and move to the next listing. The one true hard stop is
rule 3: an outreach message does not go out before Harsh says yes. Email goes through `preview_email` then `send_email` (see
`docs/MCP-AND-MAIL-SYNC.md`); the confirm token is Harsh's yes.

---

## Discovery sources

Search and apply via **LinkedIn, Wellfound, and company ATS boards only**. YC / Work at a
Startup: entry level roles only, plus founder outreach (rule 9). ZipRecruiter is also standing, but
live-browser only (see the playbook).

**Remote boards (added 2026-11-06):** Himalayas, Remotive, Jobicy, Working Nomads, and
Remote OK, harvested with `resume-tailor-service/scripts/remote_boards.py`. It filters to
engineering roles below senior, tiers every listing with `app/regions.py`
(`classify_location`), and dedupes against the dossier store. No board is asked to filter by
country. Tiers (since 2026-11-27): **Tier A** is remote open to Canada or anywhere. **Tier A2**
is remote limited to US, UK, Australian, New Zealand or another non India country's residents;
with fit 7 or higher it is second priority, except that a role that explicitly requires
living in the US is set aside (see "US location required" below). **Tier E** is a European company or a Europe only
role: kept, never silently dropped, but worked last, unless it is really good (remote, fit 8 or
higher, posted in the last 14 days), which makes it Tier A2. Anything based in India is
dropped, even when another region is also listed. Answer authorization for the country the form names. For a Canadian hire, use the
Canada answers even when the employer is based abroad. For a role restricted to another
country, use the applicable authorization and sponsorship answers below. The
board is for discovery; apply on the employer's own ATS when the listing links to one.
Within each work tier, sort by the hiring location before fit: the US first, then
worldwide hiring, then the stated country order. A role whose hiring location is only
Canada is skipped (search policy below). Keep unconfirmed hiring locations for review. Headquarters,
office addresses and working hours alone do not establish where someone can be hired. YC's site
mechanics (URL shape, apply-button selectors, dedupe key) are unverified until an agent
actually runs a live session against workatastartup.com; capture what's learned in
`docs/AGENT-PLAYBOOK.md` the same way Wellfound and ZipRecruiter are documented there. Do
not invent selectors or flows for it ahead of that.

**Research stage (added 2026-11-08):** research runs (Cursor portal sweeps following
`prompts/research-sweep.md`) stage finds with `POST /api/research` instead of creating
dossiers. Promotion to a `discovered` dossier happens from the dashboard Search tab or
`POST /api/research/<id>/promote`. Fantastic Jobs was removed on 2026-12-07 (its trial key
was refused). **Search policy since 2026-12-07 (Harsh):** apply to remote roles only, outside
Canada. Skip hybrid and on site roles everywhere, and skip any role whose hiring location is
only Canada, remote ones included; a remote role open to the US or worldwide stays in even
when Canada is also listed. At YC companies, entry level roles only (rule 9). Skip Canonical and micro1 entirely
(Harsh). The policy limits
applications, not outreach: the outreach lane stays open (rule 3). New grad and 1 to 3 year
roles are in, big companies are kept at lower priority, and there is no experience level
filter (senior and above is still dropped by title). Nothing based in India, even when
another region also matches. Country order: US, then UK, Australia, New Zealand, any other
country, Europe last. Tiers A, A2 and E are defined under "Remote boards" above. Batch work through
`resume-tailor-service/scripts/cursor_queue.py`. Prefer small startups: work them first. Big names and
employers with 1,000+ staff are still applied to, but sorted lower: keep the dossier's status, set its
`priority` to `low` with the note "big company, lower priority", and work it after the small startups in
the same tier. Never skip a role for company size alone. The old `job_registry (RDS)` pipeline and its
dossiers were removed on 2026-11-07.

There is **no** RDS `job_registry`, **no** `jobs-pipeline/` directory, and **no** hosted
database. Dossiers live in local Postgres (`jobmachine` on localhost), only behind the
service API; see "Dossier database" in the playbook. Do not start Docker for a jobs DB,
do not look for `RDS_DSN`, and do not connect Neon or run `neon deploy`: both hosted
projects were deleted on 2026-12-15 because they ran out of transfer. Do not treat "RDS discovery
lane is down" in old session notes as a current task. Existing dossiers with
`source: job_registry (RDS)` stay as historical records.

## Eligibility and screening policy

Numbers and personal specifics live in `docs/PERSONAL-ANSWERS.md`. The policy is here:

- **Canada:** authorized to work, no sponsorship needed. "Legally authorized to work" =
  Yes. "Require sponsorship now or in future" = No.
- **US roles:** "Authorized to work in the US" = Yes, "require sponsorship now or in the
  future" = No: the standing answers in `docs/PERSONAL-ANSWERS.md`, confirmed by Harsh on
  2026-12-07 (exact status is in that file). **Skip** when the listing says US
  citizens or green card holders only.
- **US location required (Harsh, 2026-12-27):** set the role aside (status `skipped`, note
  "US location required") when the listing explicitly says the hire must live or be located
  in the US (US residents only, must reside in the US, US based candidates only). Check the
  form too, before filling: a required "do you currently reside / are you located in the
  US" question, or a US state of residence with no non US option, means set it aside and
  stop. "Authorized to work in the US" alone is not this; answer it as above.
- **Relocation:** remote roles only since 2026-12-07, so hybrid and on site roles are
  skipped. If a remote role's form still asks: relocation to the US or Canada only,
  "willing to relocate" = Yes, but "are you currently located in <city>" = No.
- **Availability:** degree completed in 2026 (say Dec 2026 only when a form asks for the month), currently interning. Not available
  for immediate, all-in, drop-everything roles.
- **Working hours on forms:** Use the saved `profile.time_zone_flexibility` preference in
  the resume bank for questions about working the team's local hours or overlapping a
  named time zone. For current location or current time zone use actual home details.
  Residence, relocation, work authorization and sponsorship follow their own answers above.
- **Demographic and self-ID questions:** voluntary, leave blank. Do not answer on his
  behalf.
- Anything not covered here and not in `docs/PERSONAL-ANSWERS.md` is a rule 5 pause.

---

## Job dossiers (MANDATORY every search/apply session)

The dashboard at `http://127.0.0.1:8420/` is the detailed system of record. It opens on
**Inbox**, the decision queue. **Dossiers** is the full record editor. Google Sheets is the
compact pipeline log, not the record.

At the first touch of EVERY listing, including low-fit results, upsert its dossier and keep
the returned `id` for the rest of that listing. `capture` upserts on `job_url`, so reuse
the exact same URL per role or you create duplicates. Status must be one of:
`discovered`, `researching`, `ready`, `applying`, `applied`, `outreach`, `interview`,
`offer`, `rejected`, `skipped`, `archived`.

```
POST http://127.0.0.1:8420/api/jobs/capture
Content-Type: application/json
{
  "company": "...",
  "role": "...",
  "job_url": "...",
  "source": "LinkedIn",
  "location": "...",
  "work_mode": "...",
  "status": "discovered",
  "fit_score": 1,
  "jd_text": "<complete listing text>",
  "company_context": "<specific product/company research>",
  "notes": "<brief decision context>",
  "next_action": "...",
  "session": "<source> <YYYY-MM-DD>"
}
```

After EVERY meaningful action or decision, append a dossier event:

```
POST http://127.0.0.1:8420/api/jobs/<id>/activity
Content-Type: application/json
{
  "kind": "research|decision|applied|outreach|reply|interview|note",
  "title": "<short exact event>",
  "detail": "<what happened, answer submitted, confirmation, or reason>",
  "session": "<source> <YYYY-MM-DD>",
  "occurred_at": null,
  "external_id": null
}
```

For every application, build the evidence-backed kit first:
`POST /api/jobs/<id>/generate-kit?session=<session>`. Use its cover letter when the form
asks for one, with no approval step: it is already evidence-backed, so paste it and move
on. For an unusual question, call `POST /api/jobs/<id>/answers/generate` with
`{question,constraints,session}` and check the saved answer before using it. The endpoint
intentionally returns `needs_user_input=true` for salary, sponsorship/authorization,
start-date, and other unknown personal judgments. **Never bypass that flag.**

**Resume:** upload the original `./resume.pdf` as-is. Do not tailor unless a role really
requires it. If you do tailor, **show Harsh the actual tailored resume before it is sent**
and wait for his yes. He approves the document itself, not the idea of tailoring, so print
what changed against the original. This is the only artifact gated this way.
Include `job_id`, `job_url`, and `session` in the `POST /tailor` body so the PDF
attaches to the dossier and the artifact is logged. Details in `docs/AGENT-PLAYBOOK.md`.

## Agent orchestrator pipeline

Research, eligibility, fit scoring, the kit, answers and the review now run as one
pipeline per dossier inside the service (`resume-tailor-service/app/pipeline/`). Prefer it
over running the old research or scoring prompts yourself:

- **Enqueue:** `POST /api/pipeline/runs` with header `X-Job-Machine: dashboard` and
  `{"pipeline":"packet","job_ids":["<id>"]}`, or the `enqueue_run` tool of the
  `job-machine` MCP server. Follow it with `GET /api/pipeline/runs/<run_id>`, the MCP
  `run_status` tool, or the dashboard **Pipeline** tab.
- **It stops at the apply packet.** It never submits, sends, signs in or contacts anyone;
  applying and outreach stay with you under the hard rules above.
- **Runs only execute when the service has `PIPELINE_WORKERS` above 0.** Agents, models,
  schedules and "Use the pipeline for research" are set in **Settings**, never in code.
- A pipeline run claims the dossier in its first step, like any agent does, and stops if
  another session holds a fresh claim. A queued run has not claimed yet, so before you
  work a dossier also check `GET /api/pipeline/runs?job_id=<id>` and leave it alone if a
  packet run is queued or running.

How to retry, cancel, read stats and drain task runs: `docs/AGENT-PLAYBOOK.md`
"Agent orchestrator pipeline". The MCP setup: `docs/MCP-AND-MAIL-SYNC.md`.

## Sheet logging (retired 2026-11-27)

Do not log to the Google Sheet. Harsh dropped it: the dossier store and dashboard hold the
full record, and the webhook no longer opens from the browser.

---

## Automation browser

**Always Ego Lite, never Chrome (Harsh, 2027-01-01).** No Chrome, no claude-in-chrome or
chrome-devtools tools, no Playwright on Chrome, for any browser task. Run `ego-browser skill` first and follow the guide
it prints. Use one named TaskSpace per run, print its `spaceId`, and never reuse a space
that was handed to Harsh. Ego Lite carries his logins, so sign in only if he asks. Gotchas
per ATS are in `docs/AGENT-PLAYBOOK.md` under "Ego Lite is the apply browser". Read only
research (opening an apply page to see its real fields) is allowed in your own space;
never click the final Submit from a research run.

The isolated job Chrome profile (port 9223) below is **retired** and kept as history.
Setup for it, if it is ever needed again: `docs/BROWSER_PROFILE.md`.

**Regular Chrome over CDP no longer works and cannot be fixed.** Chrome 136 and
later refuse remote debugging on the default user data directory. Chrome still
accepts `--remote-debugging-port` and still binds the socket, then serves 404 on
every `/json/*` endpoint. Verified 2026-08-31 on Chrome 152: the default profile
404s while the isolated profile answers normally, same binary, same minute. **A
404 means this, not "Chrome is not running with debugging"**, which would be
connection refused. Do not diagnose it as a misconfiguration and do not tell
Harsh to quit Chrome and retry, because the retry returns the same 404.
`scripts/start-chrome-debug.sh` is retained only for older Chrome.

Playwright MCP and browser-use **attach** to that Chrome (`--cdp-endpoint` /
`BU_CDP_URL`). They must not launch a separate Chromium with a relative
`--user-data-dir`. The attach config is committed so every agent gets it without
setup: `.mcp.json` for Claude Code and `.cursor/mcp.json` for Cursor, both pinned
to `--cdp-endpoint http://127.0.0.1:9223` and neither setting a profile path. The
launcher owns the profile, the port is the only contract. `claude-in-chrome` is
the exception: it attaches through the Chrome extension rather than CDP, so it is
always in the regular Chrome and never in the isolated job profile.

The job profile keeps its own logins. If LinkedIn or Wellfound is signed out
there, sign in once in that window. Never copy the default Chrome profile into
`browser-profile/`.

**Only one writer per profile at a time.** Regular Chrome: one automation
driver set. Job profile: quit other users of `browser-profile/` first. Check with
`ps aux | grep [c]laude` and `ps aux | grep [p]laywright-mcp`. Concurrent
writers have corrupted dossier status and fired unintended LinkedIn invites. See
the playbook.

## Working style

- **No em-dashes anywhere**, in messages, outreach notes, or drafts. Use commas, periods,
  or colons. Prefer plain "to" or "->" over arrows.
- **No hyphenated compound words** in anything Harsh sends (notes, outreach, answers,
  cover letters): "full stack", not "full-stack"; "a person in the loop", not
  "human-in-the-loop". Reword rather than hyphenate.
- **Application answers must not read like AI (Harsh, 2026-11-24).** Keep form answers and
  essays casual, short and curated: one or two real facts, the way a person types a quick
  reply, in whatever format the field expects. No buzzwords, no tidy three part lists, no
  "I am excited to" openers, no resume tour. Fewer words beats more.
- **Check long runs every 5 minutes (since 2026-12-08, Harsh).** Any agent working a queue
  checks its workflows and its own browser spaces every 5 minutes. A run silent for 15 minutes
  is hung: stop it (`POST /api/workers/<id>/stop`) and retry once. When an agent or quota is
  out, say so in the handoff instead of looping on it. When nothing is left, close only the
  spaces you created (never Harsh's or a handed off form) and write the result in the newest
  `SESSION-HANDOFF-*.md`.
- **Check prose for AI tells before it is saved or sent (since 2026-12-08).** For every cover
  letter, answer, outreach note, email, post or README written for Harsh, follow
  `.agents/skills/avoiding-ai-writing-tells/SKILL.md` (based on Wikipedia's "Signs of AI
  writing"): start from his real facts, write plain, then run
  `python3 .agents/skills/avoiding-ai-writing-tells/scripts/check.py -` on the text (or pass a
  file) until no strong finding is left. Fix the empty claim behind a finding, not just the
  flagged word. The rules above are stricter where they overlap and still win.
- **Parallel agents claim before they touch a dossier (since 2026-11-08).** Claude,
  Cursor and Codex may run at the same time, so: before working a dossier, POST
  an activity `{"kind":"note","title":"Claimed by <agent> <session>"}`; skip any dossier
  claimed by another agent in the last 2 hours or with an `applied` event from any session;
  and re-GET the dossier immediately before any submit. Only one agent drives a browser
  apply lane at a time, except parallel Ego Lite apply agents with separate TaskSpaces and
  separate claimed dossiers. Tool status as of 2026-11-25 (Cursor out of credit, OpenCode
  free `big-pickle` only, Gemini flash lite only) is in `docs/AGENT-PLAYBOOK.md` under
  "Batch runner and fallback CLIs".
  Lanes and the live queue are in the newest `SESSION-HANDOFF-*.md`.
- **Search Gmail after filling, and again right before Submit (since 2026-11-29).** Filling a
  form has no side effects, so Gmail never blocks it. The local database stops at the Nov 7
  snapshot, so a dossier marked `ready` may already be applied or rejected. After the form is
  filled, and again immediately before any Submit, search the inbox for "thank you for applying"
  plus the company name. A confirmation or rejection means mark the dossier and do not submit.
  If Gmail is unavailable at handoff, hand off anyway with "Gmail unchecked, verify before
  Submit". An empty mail store is not a pass. Notion and Scale AI were filled twice before this.
- **Per job research (since 2026-11-09).** The dashboard Overview tab has a "Research
  this job" button that starts Cursor on the `research-job` task in
  `resume-tailor-service/app/agent_runs.py`: full JD, `apply_url` (the employer's own
  form, since board links are not apply links), company context, why this role, the kit
  (fit vs resume plus cover letter), up to 3 people, draft form answers, and a
  `research_brief` with SUMMARY, APPLY AT, GAPS, WHAT TO PUT IN, NEEDS HARSH and PEOPLE.
- **Route work by the usage meter (since 2026-11-07).** Before handing off a long task,
  run `python3 tools/ai-meter/meter.py route <direction|heavy|bulk>` and use the tool and
  command it prints. Direction and judgment stay with Claude (Codex once Claude nears its
  budget); token heavy work and bulk text go to the Cursor CLI, then Codex. Budgets and routes are in `tools/ai-meter/policy.json`; spend comes from
  CodeBurn and refreshes every 5 minutes into `logs/ai-usage.json`. Do not hold back on
  outcomes, but do send bulk work to the cheaper tool the meter names.
- Be lean for speed, not for budget: batch independent tool calls, prefer text extraction
  over screenshot loops, do not re-verify what a tool already confirmed.
- Session scratch (screenshots, UI snapshots) goes in `session-artifacts/<session>/`,
  which is gitignored, never the project root.
- Fill forms from stored data rather than an LLM per field. Write a custom answer only
  when the form genuinely needs a cover letter or "why you" essay: short, truthful,
  sourced from the resume bank.
