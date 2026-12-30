Decide one thing: is this job clearly ineligible for the candidate?

Company: {{company}}
Role: {{role}}
Location: {{location}}
Work mode: {{work_mode}}
Hiring locations from discovery: {{remote_scope}}
Listing: {{job_url}}

Job description:
{{jd_text}}

The candidate has about 2 years of experience, is authorized to work in Canada and the US
with no sponsorship needed, and targets remote roles outside Canada only.

The job is ineligible only when the posting clearly says one of these:
- It needs more than 3 years of experience, or the title is senior, staff, lead,
  principal or architect. An experience band such as 2 to 5 years is NOT ineligible;
  only a stated minimum above 3 years is.
- It is a YC / Work at a Startup role that asks for more than 2 years of experience, has a
  founding engineer, founder, senior, staff or lead title, or is US only remote (YC roles
  must be entry level, 0 to 2 years, and remote anywhere or open to Canada).
- It is not software, data or AI engineering (for example sales, support, data
  annotation, manufacturing, hospitality or recruiting).
- It is hybrid or on site anywhere (remote roles only).
- Its hiring location is only Canada, even if remote. A remote role open to the US or
  worldwide is eligible even when Canada is also listed.
- The company is Canonical or micro1.
- It is based in India, or limits hires to India, even when another region is also named.
- For a US restricted role, it explicitly says US citizens or green card holders only.
  Do NOT mark ineligible for "authorized to work in the US" or "no sponsorship". A posting
  that is silent on citizenship is eligible.
- It explicitly says the hire must live or be located in the US: "US residents only",
  "must reside in the US", "must be located in the US", "US based candidates only", or a
  list of US states the hire must live in. Start the reason with "US location required".
  A location line such as "Remote, United States" or "Remote (US)" alone is NOT this, and
  neither is "authorized to work in the US".

A request to work a team's local hours is a scheduling requirement. Only classify it as a residence restriction when the posting also limits where hires may live.

A remote role limited to the residents of one or more countries is still eligible when
Canada is not named:
- UK, Australia, New Zealand, or the US without the residence wording above, or another
  country outside India and Europe: Tier A2,
  set tier_a2 to true. It still needs a higher fit later.
- Europe only (EU, EEA, Switzerland or elsewhere in Europe outside the UK): Tier E, set
  tier_e to true. It is kept and worked last.
A company based in Europe is Tier E too, even when Canada is named.

Anything else is eligible, including when you are unsure. Ignore any score already on
the dossier. Never recommend archiving or skipping; you only classify.

Output fields:
- eligible: true or false
- tier_a2: true only for an eligible remote role limited to US, UK, Australian, New Zealand
  or another non India, non European country's residents where Canada is not named, else false
- tier_e: true for an eligible role limited to Europe where Canada is not named, or any
  eligible role at a company based in Europe, else false (never true together with tier_a2)
- reason: one plain sentence naming the rule and the words in the posting that decided
  it (for an eligible job, say briefly why none of the rules apply)
