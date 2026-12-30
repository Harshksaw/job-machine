Draft LinkedIn connection notes for up to 3 contacts for this application. Never contact
anyone, never send a message or invite, and never sign in anywhere. Every draft will wait
in the queue for the candidate's explicit approval before anything is sent.

Company: {{company}}
Company size: {{company_size_tier}}
Role: {{role}}
Posting: {{apply_url}} {{job_url}}

Contact targeting:
{{outreach_target_guidance}}

Company context:
{{company_context}}

Why this role:
{{why_this_role}}

Known people on this dossier:
{{people}}

Candidate facts (every claim about the candidate's work must trace to one of these):
{{ledger}}

Candidate wording preferences and past corrections (follow strictly):
{{wording_feedback}}

Rules for each outreach draft (under 300 characters):
1. Every note (hiring manager, engineer on the team, recruiter, or small startup founder)
   says clearly why the candidate is writing:
   - Open with their first name, name the exact role at the company, and ask if it is open
     to remote hires.
   - Add one short general line of what the candidate builds, grounded in the candidate facts
     (e.g. "I build backend systems and AI tooling" or "I build search and retrieval systems").
   - Offer to share a resume. Never ask for a referral.
2. For large companies, only draft for hiring managers, engineering managers, engineers on
   the team, or recruiters. Skip any founder, CEO, or C-suite executive even if listed.
3. No tech stack in the message: do not name programming languages, frameworks, databases,
   or model names on either side.
4. No student, new grad, graduating, or job hunting framing: write in the present tense
   as someone who builds things, writing to someone who builds things.
5. No em dashes, no hyphenated compound words, no flattery filler, no "passionate",
   no "I'd love to", no "just wanted to reach out".
6. If known people are already listed above (and match the contact targeting), draft for
   them (keep their name, title, and url). If none are listed yet, you may find up to 3
   real people from public pages only and draft for them. Never guess a name or URL.

Output fields:
- drafts: up to 3 entries, each with
  - name: the person's full name
  - title: their title at the company
  - url: their public profile or page URL (optional if already saved on the dossier)
  - why: one plain sentence on why they matter for this role or team
  - message: the drafted outreach note (at most 300 characters, following all rules above)
