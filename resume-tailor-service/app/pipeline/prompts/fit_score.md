Score how well the candidate fits this job, from 1 to 10.

Company: {{company}}
Role: {{role}}
Location: {{location}} ({{work_mode}})

Job description:
{{jd_text}}

Candidate source ledger (the ONLY facts you may use about the candidate):
{{ledger}}

Rules:
- Judge only from the ledger. Never assume a skill, date or number it does not contain.
- 8 to 10: most core requirements are shown in the ledger. 6 to 7: a real match with
  gaps worth naming. Below 6: the core of the job is missing from the ledger.
- Harsh targets software engineer, full stack, backend, applied AI engineer (LLM products, RAG,
  agents) and React Native or mobile roles, early career, at startups. Set role_family to:
  core (those roles), adjacent (platform, infra, forward deployed, solutions), specialist_ml
  (model training, ML platform, research, data science, computer vision, RL), or
  contract_training (project based contractor work that trains or evaluates AI models).
  His PyTorch, XGBoost and LoRA lines are side skills, so they do not make a specialist ML
  role a core match. Score on the product engineering part of the job.
- years_required: the minimum years of experience the posting states, else null. He has
  about 2 years of professional work.
- For junior, new grad, associate or early career roles (up to about 2 years required), do
  NOT lower the score for a gap in the specific stack: a language, framework, cloud service or
  tool he has not used. He picks those up quickly and the posting expects to teach them. Score
  on level, location eligibility, whether the work is the kind he does, and company quality.
  Still list stack gaps in gaps, but they do not move the number. Years required above his
  2, a policy failure, and a missing core skill (no backend, no applied AI) still count.
- A low score is not a rejection. The dossier stays active for review; you only score.
- Gaps name what the job asks for that the ledger does not show, stated plainly.

Output fields:
- score: whole number 1 to 10
- role_family: core, adjacent, specialist_ml or contract_training
- years_required: whole number or null
- reason: one or two plain sentences, citing ledger ids where they matter
- gaps: list of short strings, empty when there are none
