---
description: Find Tier A roles with no outreach and draft founder or recruiter emails for review
argument-hint: n=5 tier=A min_fit=7
---

Run the outreach lane in this session, because it needs judgment. `$ARGUMENTS` holds optional
`n` (default 5), `tier` (default A), `min_fit` (default 7).

1. Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py outreach --tier <tier> --n <n>`.
   It lists dossiers with no people attached. It sends nothing.
2. For each pick, read the dossier (`GET /api/jobs/<id>`). Find the right contact in its people and
   research fields. If there is no real contact or email, say so and skip it. Never guess an address.
3. Draft a short email in Harsh's voice: casual, specific to the company's product, one real question,
   no resume tour. House style: no em dashes and no hyphenated words.
4. Use the `preview_email` MCP tool (or `POST /api/mail/preview`) and show Harsh each preview.
   Send nothing until he approves that exact preview. `send_email` needs the confirm token of an
   approved preview, and the resume goes as an attachment.
5. After a real send, log an `outreach` event on the dossier.

Rules: outreach stays draft only until Harsh approves. A role that wants shipped work, links or a
portfolio we do not have yet is held and reported, not sent.
