"""Close Ego Lite task spaces whose application is finished, to free browser memory.

Harsh asked (2026-12-24) for finished tabs to be closed every so often. A space named
"quick fill <Company> ..." or "apply <Company> ..." is closed when no dossier for that company
is still open (ready or applying), or when its page shows an application confirmation. A
confirmation on a still open dossier also marks it applied. Spaces with other names (the
dashboard, the token tab) are never touched. Run from ~/bin/jm-apply-loop before each fill pass.

Usage: .venv/bin/python scripts/close_done_spaces.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess

import httpx

OPEN = {"ready", "applying"}
NAME = re.compile(r"^(?:quick fill|apply)\s+(.+?)\s+20\d\d-\d\d-\d\d", re.I)
CONFIRM = (r"thank you for applying|thanks for applying|application (?:was |has been )?"
           r"(?:submitted|received|sent)|we(?:'|’)ve received your application")

CONTROL = ('s.ownership === "user" ? await claimTaskSpace(s.name) : s.ownership === "agentDelegatedToUser"'
           ' ? await takeOverTaskSpace(s.name) : await useTaskSpace(s.name)')


def ego(script: str) -> str:
    out = subprocess.run(["ego-browser", "nodejs"], input=script, text=True, capture_output=True, timeout=900)
    return out.stdout + "\n" + out.stderr


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    raw = ego("console.log('SPACES' + JSON.stringify((await listTaskSpaces()).map(s => [s.id, s.name || ''])));")
    line = next((l for l in raw.splitlines() if l.startswith("SPACES")), "SPACES[]")
    spaces = [(i, n, NAME.match(n).group(1)) for i, n in json.loads(line[6:]) if NAME.match(n)]
    if not spaces:
        print("close done spaces: none open")
        return 0

    headers = {"Authorization": f"Bearer {os.environ['JOB_MACHINE_API_TOKEN']}", "X-Job-Machine": "dashboard"}
    http = httpx.Client(base_url=os.environ["JOB_MACHINE_API"], headers=headers, timeout=180)
    by_company: dict[str, list[dict]] = {}
    for job in http.get("/api/jobs").json():
        by_company.setdefault(job["company"].strip().lower(), []).append(job)

    plan = []
    for space_id, _name, company in spaces:
        jobs = by_company.get(company.strip().lower(), [])
        open_ids = [j["id"] for j in jobs if j["status"] in OPEN]
        plan.append({"id": space_id, "company": company, "done": bool(jobs) and not open_ids, "open": open_ids})

    dry = json.dumps(args.dry_run)
    script = f"""
const plan = {json.dumps(plan)};
const confirmRe = new RegExp({json.dumps(CONFIRM)}, "i");
const all = await listTaskSpaces();
for (const p of plan) {{
  const s = all.find(x => x.id === p.id); if (!s) continue;
  try {{
    const t = {CONTROL};
    let confirmed = false;
    if (!p.done) {{
      const text = await t.page("p1").evaluate(() => document.body ? document.body.innerText.slice(0, 20000) : "").catch(() => "");
      confirmed = confirmRe.test(text);
    }}
    const close = (p.done || confirmed) && !{dry};
    await t.finish({{ keep: close ? [] : ["p1"] }});
    console.log("RESULT" + JSON.stringify({{ id: p.id, closed: close, done: p.done, confirmed }}));
  }} catch (e) {{ console.log("RESULT" + JSON.stringify({{ id: p.id, error: String(e).slice(0, 120) }})); }}
}}
"""
    results = [json.loads(l[6:]) for l in ego(script).splitlines() if l.startswith("RESULT")]
    by_id = {p["id"]: p for p in plan}
    for r in results:
        p = by_id[r["id"]]
        if r.get("confirmed") and not args.dry_run:
            for job_id in p["open"]:
                http.post(f"/api/jobs/{job_id}/activity", json={
                    "kind": "applied", "title": "Applied", "session": "close done spaces",
                    "detail": f"Confirmation page seen in Ego Lite space {p['id']} by close_done_spaces."})
                http.patch(f"/api/jobs/{job_id}", params={"session": "close done spaces"},
                           json={"status": "applied", "next_action": "Applied; wait for a reply"})
        if r.get("done") or r.get("confirmed") or r.get("error"):
            why = "confirmation page" if r.get("confirmed") else "dossier finished" if r.get("done") else r["error"]
            verb = "would close" if args.dry_run and not r.get("error") else "closed" if r.get("closed") else "kept"
            print(f"{verb} {p['id']} {p['company']}: {why}")
    print(f"close done spaces: {sum(1 for r in results if r.get('closed'))} closed, {len(plan)} checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
