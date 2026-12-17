# Research run for Muse Code (research only)

Muse Code is Meta's terminal agent. It runs on Meta's servers, so this lane touches
public data only. Read `AGENTS.md` first (eligibility, claim rule, rules 1, 3, 5 and 8),
then follow `prompts/research-sweep.md` for who we are looking for, where to look and how to
stage a find. Everything in that file applies, with the changes below.

## What differs from the Cursor sweep

- **Never read or quote `docs/PERSONAL-ANSWERS.md`, `SESSION-HANDOFF-*.md`, the resume LaTeX
  or any application answer.** Personal details must not leave this machine through Muse.
  `resume-tailor-service/content/resume_bank.yaml` is only for a rough fit note. Do not paste
  it into a search query or a web fetch.
- **Research only.** No apply, no Submit, no Connect or Message click, no email, no Sheet
  write. Stage finds with `POST http://127.0.0.1:8420/api/research` (header
  `X-Job-Machine: dashboard`, source `Muse sweep: <portal>`). Claude scores fit and
  eligibility afterwards, so do not mark anything ready or apply.
- **Browser.** Run `ego-browser skill` first and follow the guide it prints. Create one
  named TaskSpace for this run (`muse-research-<YYYYMMDD>`), print its `spaceId`, and close
  only spaces you opened. Never reuse a space that was handed to Harsh. Read only: open job
  pages, Wellfound and LinkedIn to read, and stop at any login wall or captcha and note it.
  Never sign in. Prefer public APIs and plain web fetch over the browser when both work.
- **Parallel work.** Use subagents, one per portal group (ATS boards, remote boards, HN and
  We Work Remotely, Workable, Wellfound and YC, Canada friendly boards). Each one returns
  its staged count. Only the lead stages finds, so the same listing is not posted twice.
- **Dedupe.** `GET /api/jobs` first and skip any company that already has an `applied`,
  `email_sent` or `interview` event (AGENTS.md rule 8). The research endpoint also dedupes
  on url.

## Finish

Stop at 40 staged items or 60 minutes. End with one table: portal | found | staged | skipped
(already tracked, ineligible, senior) and a list of anything blocked by a login or captcha.
No em dashes and no hyphenated compounds in notes.
