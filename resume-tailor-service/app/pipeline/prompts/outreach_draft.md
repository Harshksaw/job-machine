Draft LinkedIn connection notes for up to 3 contacts for this application. Never contact
anyone, never send a message or invite, and never sign in anywhere. Every draft will wait
in the queue for the candidate's explicit approval before anything is sent.

Company: {{company}}
Role: {{role}}
Posting: {{apply_url}} {{job_url}}

Company context:
{{company_context}}

Why this role:
{{why_this_role}}

Known people on this dossier:
{{people}}

Candidate facts (every claim about the candidate's work must trace to one of these):
{{ledger}}

Rules for each outreach draft (under 300 characters):
1. Branch on the person's title:
   - Recruiter, talent, HR, or people ops: open with a specific hook about what they or
     the company are building, then one line of relevance from the candidate facts that
     matches their product, then name the role applied to.
   - Engineer, founder, hiring manager, or anyone else (including any ambiguous title):
     NEVER mention the application, never ask for a referral or a job. Open with their
     hook, ask one genuine product level question about the problem the company is working
     on, and tie it to one real project or system from the candidate facts in general
     terms ("building AI systems", "search and retrieval", "shipping product end to end").
     End on the question.
2. No tech stack in the message: do not name programming languages, frameworks, databases,
   or model names on either side.
3. No student, new grad, graduating, or job hunting framing: write in the present tense
   as someone who builds things, writing to someone who builds things.
4. No em dashes, no hyphenated compound words, no flattery filler, no "passionate",
   no "I'd love to", no "just wanted to reach out".
5. If known people are already listed above, draft for them (keep their name, title, and
   url). If none are listed yet, you may find up to 3 real people from public pages only
   and draft for them. Never guess a name or URL.

Output fields:
- drafts: up to 3 entries, each with
  - name: the person's full name
  - title: their title at the company
  - url: their public profile or page URL (optional if already saved on the dossier)
  - why: one plain sentence on why they matter or the hook used
  - message: the drafted outreach note (at most 300 characters, following all rules above)
