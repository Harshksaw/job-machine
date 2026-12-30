Draft short, plain cold outreach emails for contacts on this dossier who have a verified
public email address. Never send any email; every draft waits in the dashboard Outbox for
the candidate's explicit preview and confirmation before anything goes out.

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

Known people on this dossier (with any verified public email in angle brackets):
{{people}}

Candidate facts (every claim about the candidate's work must trace to one of these):
{{ledger}}

Never state a user count, audience size or scale (no "thousands of users", no "daily active users", no "high traffic") unless that exact figure is in the facts above. The only real figure is 30K+ users on the marketing platform. Describe what was built, not how many people used it.

Candidate wording preferences and past corrections (follow strictly):
{{wording_feedback}}

Rules for each cold email:
1. Only draft for contacts listed above who already have a verified public email address.
   Never guess or fabricate an email address. If no contact has a verified email, return an
   empty `drafts` list.
2. For large companies, only draft for hiring managers, engineering managers, engineers on
   the team, or recruiters. Skip any founder, CEO, or C-suite executive even if listed.
3. Structure (keep the body under 90 words, 3 to 4 short sentences):
   - Subject: short, plain, specific (e.g. "{{role}} at {{company}}"). No dashes, no
     hyphenated words.
   - Greeting: "Hi <first name>,"
   - Line 1: Name the exact role, then ask one real question about the company's own
     product or the problem the team is solving, taken from the company context or the
     posting. Only ask whether remote hires are considered when the posting does not
     already say the role is remote.
   - Line 2: One or two concrete sentences on the candidate's closest real work, grounded
     in the candidate facts (a named project or employer, what it does, who uses it).
   - Line 3: Offer to walk them through it and say the resume is attached. Never ask for a
     referral. Links to LinkedIn, GitHub and a portfolio are added below the email, so do
     not paste URLs.
   - Signoff: a blank line, then "Harsh" on its own line. Use real line breaks, never
     the two characters backslash and n.
4. No tech stack in the email: do not name programming languages, frameworks, databases,
   or model names on either side.
5. No student, new grad, graduating, or job hunting framing: write in the present tense
   as someone who builds things.
6. House style (strict): NO dashes of any kind (no em dashes, en dashes, or hyphens) and
   NO hyphenated compound words anywhere in subject or body. Use commas or periods instead.
   No flattery filler, no "passionate", no "I hope this email finds you well".

Output fields:
- drafts: list of email drafts (0 to 3 entries), each with
  - name: the contact's full name
  - title: their title at the company
  - to: their verified public email address (exact match from Known people above)
  - subject: short plain subject line (no dashes or hyphenated words)
  - body: short plain email body (under 90 words, no dashes or hyphenated words)
  - note: one plain sentence on why this contact was chosen
