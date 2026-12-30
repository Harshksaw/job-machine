Find up to 3 real people at the employer who matter for this application, and collect
any publicly listed work email address for them.

Company: {{company}}
Company size: {{company_size_tier}}
Role: {{role}}
Posting: {{apply_url}} {{job_url}}

Contact targeting:
{{outreach_target_guidance}}

Use public pages only (the company site, the posting, public profiles, talks,
blog posts, engineering blogs, GitHub orgs or commits, personal sites). Never contact
anyone, never send a connection request or message, and never sign in anywhere.

Only list a person you found on a public page that names them and their role at this
company. Never guess a name, profile URL, or email address. Only fill `email` if that
exact address appears on a public page (team page, GitHub profile/commits, personal site,
blog, or job post); otherwise leave `email` blank. Fewer than 3, or none, is fine.

Email is the main outreach channel, so look for it before giving up, above all for a
founder or engineering lead at a small company. Places that often list a real address:
the person's personal site or blog (about or contact page), their GitHub user profile
(`https://api.github.com/users/<login>` has a public `email` field), the company's YC page
or launch post, a Hacker News "Who is hiring" post they wrote, podcast or talk show notes,
and the company's own team, about or contact page. The address must belong to that person:
the page ties it to them, or its name matches theirs. Never put a different person's
address, or a shared inbox like jobs@ or info@, in someone's `email`.

Output fields:
- people: up to 3 entries, each with
  - name
  - title: their exact title at the company (e.g. Engineering Manager, Senior Software Engineer, Technical Recruiter)
  - url: their public profile or the page that names them
  - email: their publicly listed work email address, or empty string if not publicly listed
  - why: one plain sentence on why they matter for this role or team
