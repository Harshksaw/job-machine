"""Submit quick filled forms that pass every gate, then mark the dossier applied.

Harsh, 2026-12-24: "dont wait for me complete and submit". Quick fill itself never submits
(app/fillers/scripts/common.js). This separate step, run from ~/bin/jm-apply-loop after the fill
pass, looks at each Ego Lite space named "quick fill <Company> <date>" and submits it only when:
  - exactly one dossier for that company is open (ready or applying) and none is applied,
    interviewing or rejected, and that dossier has no applied event;
  - no other agent claimed it in the last two hours;
  - Gmail holds no application confirmation for the company;
  - the page shows no CAPTCHA.
The ATS still enforces its own required fields, so an incomplete form is rejected by the site and
nothing is sent. The dossier is marked applied only when a confirmation page appears; otherwise a
note with the page's errors is logged and the space is kept for Harsh.

Usage: .venv/bin/python scripts/submit_ready_fills.py [--dry-run] [--limit 3]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402

from app.mail.gmail import GmailClient, HttpTransport, load_credentials  # noqa: E402
from gmail_mark_applied import confirmed  # noqa: E402

NAME = re.compile(r"^quick fill\s+(.+?)\s+20\d\d-\d\d-\d\d", re.I)
OPEN = {"ready", "applying"}
DONE = {"applied", "interview", "rejected", "offer"}
OWN_SESSIONS = ("mac fill worker", "claude apply", "submit ready fills")
SESSION = "submit ready fills"
CONFIRM = (r"thank you for (applying|your application|your interest)|thanks for applying|"
           r"application (was |has been )?(submitted|received|sent)|we(?:'|’)ve received your application|"
           r"successfully applied|your application was sent")
CONTROL = ('s.ownership === "user" ? await claimTaskSpace(s.name) : s.ownership === "agentDelegatedToUser"'
           ' ? await takeOverTaskSpace(s.name) : await useTaskSpace(s.name)')


def ego(script: str) -> str:
    out = subprocess.run(["ego-browser", "nodejs"], input=script, text=True, capture_output=True, timeout=900)
    return out.stdout + "\n" + out.stderr


def other_claim(job: dict, now: datetime) -> bool:
    for a in job.get("activities") or []:
        title, session = (a.get("title") or "").lower(), (a.get("session") or "").lower()
        if "claim" not in title or any(s in session for s in OWN_SESSIONS) or not a.get("occurred_at"):
            continue
        if now - datetime.fromisoformat(a["occurred_at"]) < timedelta(hours=2):
            return True
    return False


def submit_script(space_id: int, dry: bool) -> str:
    return f"""
const confirmRe = new RegExp({json.dumps(CONFIRM)}, "i");
const s = (await listTaskSpaces()).find(x => x.id === {space_id});
const out = {{ id: {space_id} }};
if (!s) {{ out.gone = true; }} else {{
  const t = {CONTROL};
  const page = t.page("p1");
  try {{
    const pre = await page.evaluate(() => {{
      const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
      const captcha = [...document.querySelectorAll('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')]
        .some(e => vis(e) && !/invisible|size=invisible/.test(e.getAttribute("src") || e.getAttribute("data-size") || ""));
      const btns = [...document.querySelectorAll('button, input[type=submit]')].filter(b => vis(b) && !b.disabled)
        .filter(b => /^\\s*(submit( your)?( application)?|apply|send application)\\s*$/i.test(b.innerText || b.value || ""));
      return {{ captcha, buttons: btns.length }};
    }});
    out.captcha = pre.captcha; out.buttons = pre.buttons;
    if (!pre.captcha && pre.buttons && !{json.dumps(dry)}) {{
      await page.evaluate(() => {{
        const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
        const b = [...document.querySelectorAll('button, input[type=submit]')].filter(b => vis(b) && !b.disabled)
          .find(b => /^\\s*(submit( your)?( application)?|apply|send application)\\s*$/i.test(b.innerText || b.value || ""));
        b.scrollIntoView({{ block: "center" }}); b.click();
      }});
      await page.waitForTimeout(9000);
      const post = await page.evaluate(() => ({{ url: location.href, text: (document.body?.innerText || "").slice(0, 30000),
        errors: [...document.querySelectorAll('[role=alert], .error, [class*=error], [aria-invalid=true]')].map(e => (e.innerText || e.getAttribute("aria-label") || e.name || "").trim()).filter(Boolean).slice(0, 6) }}));
      out.submitted = true;
      out.confirmed = confirmRe.test(post.text) || /confirmation|thank/i.test(post.url);
      out.errors = post.errors.map(e => e.slice(0, 100));
    }}
  }} catch (e) {{ out.error = String(e).slice(0, 160); }}
  await t.finish({{ keep: out.confirmed ? [] : ["p1"] }});
}}
console.log("RESULT" + JSON.stringify(out));
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()

    raw = ego("console.log('SPACES' + JSON.stringify((await listTaskSpaces()).map(s => [s.id, s.name || ''])));")
    line = next((l for l in raw.splitlines() if l.startswith("SPACES")), "SPACES[]")
    spaces = [(i, NAME.match(n).group(1)) for i, n in json.loads(line[6:]) if NAME.match(n)]
    if not spaces:
        print("submit ready fills: no quick fill spaces")
        return 0

    headers = {"Authorization": f"Bearer {os.environ['JOB_MACHINE_API_TOKEN']}", "X-Job-Machine": "dashboard"}
    http = httpx.Client(base_url=os.environ["JOB_MACHINE_API"], headers=headers, timeout=180)
    jobs = http.get("/api/jobs").json()
    gmail = GmailClient(HttpTransport(load_credentials()))
    now = datetime.now(timezone.utc)
    done = 0
    for space_id, company in spaces:
        if done >= args.limit:
            break
        same = [j for j in jobs if j["company"].strip().lower() == company.strip().lower()]
        open_jobs = [j for j in same if j["status"] in OPEN]
        if len(open_jobs) != 1 or any(j["status"] in DONE for j in same):
            continue
        job = http.get(f"/api/jobs/{open_jobs[0]['id']}").json()
        acts = job.get("activities") or []
        if any(a.get("kind") == "applied" for a in acts) or other_claim(job, now):
            print(f"skip {company}: applied event or another agent's claim")
            continue
        if any((a.get("title") or "").startswith("Auto submit") for a in acts):
            continue  # tried once already; Harsh looks at it, never a second automatic click
        if confirmed(gmail, company, 120):
            print(f"skip {company}: Gmail already has a confirmation")
            continue
        if not args.dry_run:
            http.post(f"/api/jobs/{job['id']}/activity", json={
                "kind": "note", "title": f"Claimed by {SESSION}", "session": SESSION,
                "detail": f"All gates passed for the quick fill in Ego Lite space {space_id}; submitting."})
        res = next((json.loads(l[6:]) for l in ego(submit_script(space_id, args.dry_run)).splitlines()
                    if l.startswith("RESULT")), {"error": "no result"})
        if res.get("captcha") or not res.get("buttons"):
            why = "CAPTCHA on the page" if res.get("captcha") else res.get("error") or "no submit button found"
            print(f"left {company}: {why}")
            if not args.dry_run:
                http.post(f"/api/jobs/{job['id']}/activity", json={
                    "kind": "note", "title": "Auto submit skipped", "session": SESSION,
                    "detail": f"Space {space_id}: {why}. Harsh submits by hand."})
            continue
        if args.dry_run:
            print(f"would submit {company} (space {space_id})")
            continue
        done += 1
        if res.get("confirmed"):
            http.post(f"/api/jobs/{job['id']}/activity", json={
                "kind": "applied", "title": "Applied", "session": SESSION,
                "detail": f"Auto submitted from Ego Lite space {space_id} after every gate passed; confirmation page seen."})
            http.patch(f"/api/jobs/{job['id']}", params={"session": SESSION},
                       json={"status": "applied", "next_action": "Applied; wait for a reply"})
            print(f"applied {company} (space {space_id})")
        else:
            detail = (f"Clicked Submit in space {space_id} but saw no confirmation. Page errors: "
                      f"{res.get('errors') or res.get('error') or 'none shown'}. Check the space; "
                      "do not resubmit before checking Gmail.")
            http.post(f"/api/jobs/{job['id']}/activity", json={
                "kind": "note", "title": "Auto submit unconfirmed", "session": SESSION, "detail": detail})
            print(f"unconfirmed {company}: {res.get('errors')}")
    print(f"submit ready fills: {done} clicked (see applied or unconfirmed lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
