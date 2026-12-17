# Follow up tasks from the 2026-12-15 research space files

Source: four files Harsh exported to Downloads on 2026-12-15 (all the same research):
`Job-search-research-space-source-2026-12-15.md` is the full one. Read it, then `AGENTS.md`.
Research only. Nothing is applied, sent, connected or messaged, and no dossier is created.

The source file assumes Harsh would relocate and ask for visa sponsorship. He has not said so,
and AGENTS.md wins: remote roles only, never mention a visa or sponsorship in a message, and
outreach follows rule 3 (name the role, ask if it is open to remote hires, one general line of
what he builds, no tech stack, no em dashes, no hyphenated words, no student or job hunting
framing). Do not copy its draft messages.

Already handled (do not redo): Affirm, DataVisor, PointClickCare, Quora, raydar and SkillBench
are applied. CSC Generation, Motorola and Kindl AI are archived or skipped. OpenBuilder is in
research. Check `GET http://127.0.0.1:8420/api/jobs` by company before touching any company.

## Task 1: resolve the discovery only roles

Agility PR Solutions (Junior AI Software Developer, and Junior Software Developer, Content
Integration and Data Pipelines) and Gradient MSP (Junior Full Stack Developer). Find each
employer's own ATS posting, confirm it is live, and read where hiring is allowed. Stage a role
with `POST /api/research` (header `X-Job-Machine: dashboard`, preset `portal-sweep`, source
`Haiku followup: <portal>`, full description) only if it is remote and not Canada only. A role
open only to Canada is a skip: do not stage it, just report it. Report each role as
staged, skipped (why) or unresolved.

## Task 2: people mining for outreach

Companies: Lindy, STRATOS Technologies, Kira, Resonance, Almedia, FintechOS, Epic Brands,
Sitemate, Finder, Boldspace (Boldstream), Surevine, MedBoard, Kindl AI, OpenBuilder.
For each, confirm from public pages (company site, team page, the job post, GitHub, their own
writing) the people named in the source file's contact table, and add an engineer or founder
if one is visible. Check `GET /api/people` first so nobody is duplicated. Save each with
`POST /api/people` as `{name, title, company, role, job_id:"", linkedin_url, links, status:
"to-reach", hook, message:"", notes}`. Rules:
- Record a `linkedin_url` only if you actually saw that exact URL. Never guess one.
- Record an email only if it is published on a page you read (STRATOS publishes one for the
  talent lead). Never infer a pattern.
- `hook` is something specific they posted, wrote or shipped, with the source link in `notes`.
  No hook, no record.
- Leave `message` empty. Drafting is done later by Claude from the saved record.
- More than 3 people at one company: mark the rest `queued`.
Open no browser and click Connect or Message nowhere. Finish with a table: company | people
saved | with hook | skipped and why.
