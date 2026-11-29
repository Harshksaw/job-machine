---
name: "source-command-jm-status"
description: "One report of workflows, agents, spend left, and what needs Harsh"
---

# source-command-jm-status

Use this skill when the user asks to run the migrated source command `jm-status`.

## Command Template

Run `cd resume-tailor-service && .venv/bin/python scripts/jm.py status` and summarise it:

- **Running and queued:** who is working on what, and on which agent.
- **Blocked:** the reason for each, and whether it needs Harsh or just a retry.
- **Finished since last time:** what reached handoff and needs his review.
- **Capacity:** each agent's health and the spend left today and this week. Call out anything over budget.
- **Needs Harsh:** captchas, logins, approvals, authorization answers.

Keep it to a short list. Point to the Live tab on the dashboard for the live view.
