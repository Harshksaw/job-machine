"""Send one approved LinkedIn note per cycle through Ego Lite, at a human pace.

Run by step 8 of scripts/mac-autonomous-loop.sh every 15 minutes. Harsh approves the exact
note (Person status `approved`, AGENTS.md rule 3); this script only sends that text, never
writes or changes it. Pacing, caps, the stop switch and every failure rule live in
app/outreach_guard.py. Logs: logs/outreach-sender.jsonl, screenshots in logs/outreach-shots/.

  .venv/bin/python scripts/outreach_send.py --dry-run     plan only, no browser
  .venv/bin/python scripts/outreach_send.py --probe       open the next profile, click nothing
  .venv/bin/python scripts/outreach_send.py               send at most one note
  .venv/bin/python scripts/outreach_send.py --status      health, holds, stop switch
  .venv/bin/python scripts/outreach_send.py --linkedin-ok exit 0 when LinkedIn steps may run
  .venv/bin/python scripts/outreach_send.py --clear [--release ID ...]   after Harsh checked

Needs ~/.jm-remote (JOB_MACHINE_API, JOB_MACHINE_API_TOKEN), sourced by the loop.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))

import httpx  # noqa: E402

from app import outreach_guard as g  # noqa: E402

SESSION = "outreach sender"
SPACE = "outreach sender"
EGO_TIMEOUT = 240
PERSON_FIELDS = ("name", "title", "company", "role", "job_id", "linkedin_url", "links",
                 "status", "hook", "message", "notes")

# Browser part. Runs inside `ego-browser nodejs`; prints CLICKED right before pressing Send and
# one RESULT line at the end. The flow follows docs/AGENT-PLAYBOOK.md "Profile menus live in an
# open shadow root": scope everything to the profile top card, poll for the late invite dialog,
# verify Pending after every send. It never touches "People you may know".
JS = r"""
const P = __PERSON__;
const PROBE = __PROBE__;
const SHOT = __SHOT__;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const jitter = (a, b) => a + Math.floor(Math.random() * (b - a));
const HELP = String.raw`
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  // Every open shadow root, not only #interop-outlet: the 2026-12 invite dialog can live elsewhere.
  const roots = () => { const r = [document];
    for (let i = 0; i < r.length && i < 50; i++) for (const e of r[i].querySelectorAll('*')) if (e.shadowRoot) r.push(e.shadowRoot);
    return r; };
  const is = (e, re) => re.test((e.innerText || '').trim()) || re.test((e.getAttribute('aria-label') || '').trim());
  const all = (sel) => roots().flatMap((r) => [...r.querySelectorAll(sel)]).filter(vis);
  const label = (e) => ((e.innerText || '') + ' ' + (e.getAttribute('aria-label') || '')).trim();
  const DEG = /·\s*(1st|2nd|3rd\+?)\b/;
  const card = () => {
    const h = document.querySelector('main h1'); const old = h && h.closest('section');
    if (old && DEG.test(old.innerText)) return old;
    // 2026-12 layout: no h1. The card is the smallest block around a visible More button that
    // also shows the degree marker; the sticky header copy has no degree marker.
    for (const m of [...document.querySelectorAll('button[aria-label="More"]')].filter(vis)) {
      let n = m.parentElement;
      for (let i = 0; i < 10 && n; i++, n = n.parentElement) {
        if (DEG.test(n.innerText || '')) { if (n.querySelectorAll('button, a').length <= 25) return n; break; }
      }
    }
    return old;
  };
  const noteBox = () => all('textarea#custom-message')[0] || all('[role=dialog] textarea, dialog textarea, [aria-modal=true] textarea')[0];
  const bodyText = () => roots().map((r) => (r.body || r).innerText || '').join('\n');
`;
const run = (fn, arg) => page.evaluate(`(() => { ${HELP}; return (${fn.toString()})(${JSON.stringify(arg ?? null)}); })()`);
const out = { kind: "error", detail: "" };
let page, task, clicked = false, keep = [];
const blockers = () => run(() => {
  const t = bodyText(); const u = location.href;
  if (/checkpoint|security check|verify you.?re a human|captcha/i.test(u + ' ' + t.slice(0, 4000))) return 'captcha';
  if (/authwall|\/login|\/uas\//.test(u) || /Sign in to view|Join LinkedIn/i.test(t.slice(0, 2000))) return 'login';
  if (/account (has been|is) restricted|temporarily restricted/i.test(t)) return 'restricted';
  if (/weekly invitation limit|reached the weekly|too many invitations/i.test(t)) return 'invite_limit';
  return '';
});
const poll = async (body, ms) => { for (let i = 0; i < ms / 500; i++) { const v = await run(body); if (v) return v; await sleep(500); } return null; };
const fail = (kind, detail) => { out.kind = kind; out.detail = detail; };
try {
  const entry = (await listTaskSpaces()).find((s) => s.name === "__SPACE__");
  task = !entry ? await createTaskSpace("__SPACE__")
    : entry.ownership === "user" ? await claimTaskSpace("__SPACE__")
    : entry.ownership === "agentDelegatedToUser" ? await takeOverTaskSpace("__SPACE__")
    : await useTaskSpace("__SPACE__");
  page = task.page("p1");
  // LinkedIn often never fires "load"; once navigation committed, the DOM is usable.
  try { await page.goto(P.linkedin_url, { timeout: 30000 }); }
  catch (e) { if (!/navigation committed|timed out/i.test(String(e && e.message || e))) throw e; }
  let b = await blockers();
  if (b) throw { kind: b, detail: `on profile load (${await page.url()})` };
  const loaded = await poll(() => !!card(), 20000);
  if (!loaded) { b = await blockers(); throw b ? { kind: b, detail: "profile did not load" } : { kind: "selector", detail: "profile top card not found" }; }
  const st = await run(() => {
    const c = card(); const t = c.innerText;
    const btns = [...c.querySelectorAll('button, a')].filter(vis);
    const h = document.querySelector('main h1');
    return { name: ((h && c.contains(h) ? h.innerText : t.split('\n').find((l) => l.trim())) || '').trim(), text: t,
      pending: btns.some((e) => /^Pending\b|Pending, click to withdraw/i.test(label(e))),
      first: /·\s*1st\b|\b1st degree/i.test(t),
      connect: btns.some((e) => /^Invite .* to connect$/i.test(e.getAttribute('aria-label') || '')),
      more: btns.some((e) => (e.getAttribute('aria-label') || '') === 'More') };
  });
  const surname = P.name.trim().split(/\s+/).pop().toLowerCase();
  if (!st.text.toLowerCase().includes(surname)) throw { kind: "identity_mismatch", detail: `profile shows "${st.name}", expected ${P.name}` };
  if (st.pending) throw { kind: "already_pending", detail: "profile already shows Pending" };
  if (st.first) throw { kind: "already_connected", detail: "already a 1st degree connection" };
  if (!st.connect && !st.more) throw { kind: "selector", detail: "no Connect or More button in the top card" };
  // Read the profile for a moment like a person would.
  await page.mouse.move(600, 500);
  await page.mouse.wheel(0, jitter(300, 700), { label: "read the profile" });
  await sleep(jitter(4000, 9000));
  await page.mouse.wheel(0, -900, { label: "back to the top" });
  await sleep(jitter(1000, 2500));
  if (PROBE && st.connect) throw { kind: "probe_ok", detail: `direct Connect button for ${st.name}` };
  if (PROBE) {
    await run(() => [...card().querySelectorAll('button')].filter(vis).find((e) => (e.getAttribute('aria-label') || '') === 'More').click());
    const items = await poll(() => { const pdf = all('*').find((e) => e.children.length === 0 && /^Save to PDF$/.test((e.innerText || '').trim()));
      if (!pdf) return ''; let box = pdf; for (let i = 0; i < 4 && box.parentElement; i++) box = box.parentElement;
      return (box.innerText || '').split('\n').map((x) => x.trim()).filter(Boolean).join(' | ').slice(0, 300); }, 6000);
    await page.keyboard.press("Escape");
    throw { kind: items ? "probe_ok" : "selector", detail: items ? `More menu for ${st.name}: ${items}` : "More menu did not open (no Save to PDF item)" };
  }
  // 2026-12-27: LinkedIn's new menus ignore a synthetic element.click() (the More menu stayed
  // open and no dialog came). Connect is pressed with a real pointer click at its center.
  if (st.connect) {
    const at = await run(() => { const e = [...card().querySelectorAll('button, a')].filter(vis).find((x) => /^Invite .* to connect$/i.test(x.getAttribute('aria-label') || ''));
      const r = e.getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; });
    await page.mouse.click(at.x, at.y, { label: "Connect" });
  } else {
    await run(() => [...card().querySelectorAll('button')].filter(vis).find((e) => (e.getAttribute('aria-label') || '') === 'More').click());
    const menu = await poll(() => {
      const pdf = all('*').find((e) => e.children.length === 0 && /^Save to PDF$/.test((e.innerText || '').trim()));
      if (!pdf) return '';
      let box = pdf; for (let i = 0; i < 8 && box; i++) { box = box.parentElement || box.getRootNode().host;
        if (box && [...box.querySelectorAll('*')].some((e) => /^Connect$/.test((e.innerText || '').trim()))) break; }
      const items = box ? [...box.querySelectorAll('[role=button], [role=menuitem], button, div')].filter(vis) : [];
      const con = items.find((e) => /^Connect$/.test((e.innerText || '').trim()) && e.children.length <= 3);
      if (con) { const it = con.closest('[role=menuitem], [role=button], button') || con; const r = it.getBoundingClientRect();
        return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; }
      const txt = box ? box.innerText : '';
      if (/Pending|Withdraw/.test(txt)) return 'pending';
      if (/Remove connection/.test(txt)) return 'connected';
      return 'noconnect';
    }, 6000);
    if (!menu) throw { kind: "selector", detail: "More menu did not open (no Save to PDF item)" };
    if (menu === "pending") throw { kind: "already_pending", detail: "menu shows Pending" };
    if (menu === "connected") throw { kind: "already_connected", detail: "menu shows Remove connection" };
    if (menu === "noconnect") throw { kind: "no_connect", detail: "no Connect in the More menu (Follow only?)" };
    await sleep(jitter(400, 900));
    await page.mouse.click(menu.x, menu.y, { label: "Connect in the More menu" });
  }
  const dlg = await poll(() => {
    const t = bodyText();
    if (/weekly invitation limit|reached the weekly/i.test(t)) return 'limit';
    if (all('input[type=email]').length && /email/i.test(t)) return 'email';
    return all('button').some((e) => is(e, /^Add a note$/i)) ? 'note' : '';
  }, 10000);
  if (dlg === "limit") throw { kind: "invite_limit", detail: "LinkedIn weekly invitation limit dialog" };
  if (dlg === "email") throw { kind: "email_required", detail: "LinkedIn asks for their email address to connect" };
  if (!dlg) throw { kind: "selector", detail: "invite dialog never showed Add a note" };
  const noteAt = await run(() => { const bs = all('button').filter((x) => is(x, /^Add a note$/i)); const e = bs[bs.length - 1]; const r = e.getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; });
  await page.mouse.click(noteAt.x, noteAt.y, { label: "Add a note" });
  const area = await poll(() => {
    if (noteBox()) return 'ok';
    return /personalized invitations|Premium to personalize|out of personalized/i.test(bodyText()) ? 'limit' : '';
  }, 10000);
  if (area === "limit") throw { kind: "note_limit", detail: "out of personalized invitations for now" };
  if (!area) throw { kind: "selector", detail: "note box (textarea#custom-message) never appeared" };
  await run(() => { const a = noteBox(); a.focus(); a.select(); });
  await page.keyboard.insertText(P.message);
  await sleep(jitter(1500, 3500));
  let same = await run((m) => noteBox().value === m, P.message);
  if (!same) {
    await run((m) => { const a = noteBox();
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(a, m);
      a.dispatchEvent(new Event('input', { bubbles: true })); }, P.message);
    same = await run((m) => noteBox().value === m, P.message);
  }
  if (!same) throw { kind: "selector", detail: "note box text did not match the approved note; not sent" };
  const ready = await run(() => all('button').some((e) => is(e, /^Send( invitation)?$/i) && !e.disabled));
  if (!ready) throw { kind: "selector", detail: "Send button missing or disabled" };
  console.log("CLICKED");
  clicked = true;
  const sendAt = await run(() => { const e = all('button').find((x) => is(x, /^Send( invitation)?$/i) && !x.disabled); const r = e.getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; });
  await page.mouse.click(sendAt.x, sendAt.y, { label: "Send invitation" });
  const after = await poll(() => {
    if (/weekly invitation limit|reached the weekly/i.test(bodyText())) return 'limit';
    const c = card(); return c && [...c.querySelectorAll('button, a')].filter(vis).some((e) => /^Pending\b|Pending, click to withdraw/i.test(label(e))) ? 'pending' : '';
  }, 15000);
  if (after === "pending") fail("sent", "profile shows Pending after Send");
  else if (after === "limit") fail("invite_limit", "limit dialog after Send; profile not Pending");
  else fail("unclear", "clicked Send but the profile never showed Pending");
} catch (e) {
  if (e && e.kind) fail(e.kind, e.detail || "");
  else fail(clicked ? "unclear" : "error", String(e && e.message || e).slice(0, 200));
}
if (!["sent", "already_pending", "probe_ok"].includes(out.kind) && page) {
  try { out.screenshot = await page.screenshot({ path: SHOT }); } catch {}
}
if (["captcha", "login", "restricted"].includes(out.kind)) keep = ["p1"];
try { if (task) await task.finish({ keep }); } catch {}
console.log("RESULT" + JSON.stringify(out));
"""


def browser_script(person: dict, probe: bool, shot: Path) -> str:
    return (JS.replace("__PERSON__", json.dumps({k: person.get(k) for k in ("name", "linkedin_url", "message")}))
              .replace("__PROBE__", "true" if probe else "false")
              .replace("__SHOT__", json.dumps(str(shot)))
              .replace("__SPACE__", SPACE))


def parse_result(stdout: str) -> dict:
    """The RESULT line, or what a missing one means: after CLICKED it is unclear, never a retry."""
    for line in reversed(stdout.splitlines()):
        if line.startswith("RESULT"):
            try:
                return json.loads(line[6:])
            except ValueError:
                break
    if "CLICKED" in stdout:
        return {"kind": "unclear", "detail": "browser run ended after Send was clicked, with no result"}
    return {"kind": "ego_down", "detail": (stdout.strip().splitlines() or ["no output"])[-1][:200]}


def run_browser(script: str) -> dict:
    try:
        proc = subprocess.run(["ego-browser", "nodejs"], input=script, text=True,
                              capture_output=True, timeout=EGO_TIMEOUT)
        return parse_result((proc.stdout or "") + "\n" + (proc.stderr or ""))
    except FileNotFoundError:
        return {"kind": "ego_down", "detail": "ego-browser is not installed or not on PATH"}
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        res = parse_result(partial)
        if res["kind"] == "ego_down":
            res["detail"] = f"Ego Lite run timed out after {EGO_TIMEOUT}s"
        return res


def api() -> httpx.Client:
    headers = {"Authorization": f"Bearer {os.environ.get('JOB_MACHINE_API_TOKEN', '')}",
               "X-Job-Machine": "dashboard"}
    return httpx.Client(base_url=os.environ["JOB_MACHINE_API"], headers=headers, timeout=60)


def put_person(http: httpx.Client, person: dict, **changes) -> None:
    body = {k: person.get(k) for k in PERSON_FIELDS if person.get(k) is not None}
    body.update(changes)
    http.put(f"/api/people/{person['id']}", json=body).raise_for_status()


def add_note(person: dict, text: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    return ((person.get("notes") or "").rstrip() + f"\n[{stamp}] {SESSION}: {text}").strip()


def record_sent(http: httpx.Client, person: dict, kind: str) -> None:
    what = "LinkedIn invite with the approved note sent" if kind == "sent" else "Invite was already pending"
    put_person(http, person, status="sent", notes=add_note(person, what))
    if person.get("job_id"):
        http.post(f"/api/jobs/{person['job_id']}/activity", json={
            "kind": "outreach", "title": f"LinkedIn note to {person['name']}", "session": SESSION,
            "detail": f"{what} ({person.get('linkedin_url')}). Note: {person.get('message')}"})


def record_hold(http: httpx.Client, person: dict, reason: str) -> None:
    try:
        put_person(http, person, notes=add_note(person, f"held, not sent: {reason}"))
    except httpx.HTTPError:
        pass  # the hold itself lives in the local state; the note is only for the dashboard


def lock():
    g.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(g.LOG_DIR / ".outreach-sender.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return fh


def cycle(args, settings: g.Settings, now: datetime, http_factory=api, browser=run_browser) -> dict:
    state = g.load_state()
    crashed = g.recover_crash(state)
    if crashed:
        g.save_state(state)
        g.log_event({"person": crashed["id"], "name": crashed.get("name"), "kind": "unclear",
                     "action": "hold", "alert": True,
                     "reason": "previous send started and never finished; held for Harsh"})
    ok, why = g.may_send(state, now, settings)
    if not ok and not args.probe:
        print(f"outreach sender: skip ({why})")
        return {"action": "wait", "reason": why}
    try:
        http = http_factory()
        people = http.get("/api/people").json()
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        state, out = g.apply_result(state, None, {"kind": "api_down", "detail": str(exc)[:200]}, now, settings)
        g.save_state(state)
        g.log_event(out)
        print(f"outreach sender: API unreachable ({exc})")
        return out
    person, to_hold = g.pick_next(people, state)
    for p, problem in to_hold:
        if not args.dry_run and not args.probe:
            state.setdefault("held", {})[p["id"]] = problem
            record_hold(http, p, problem)
        g.log_event({"person": p["id"], "name": p.get("name"), "kind": "bad_note", "action": "hold",
                     "alert": True, "reason": problem, "dry_run": bool(args.dry_run or args.probe)})
    if not args.dry_run and not args.probe:
        g.save_state(state)
    if person is None:
        print("outreach sender: no approved LinkedIn notes waiting")
        return {"action": "idle"}
    if args.dry_run:
        row = g.log_event({"person": person["id"], "name": person["name"], "company": person.get("company"),
                           "kind": "would_send", "action": "dry_run", "url": person.get("linkedin_url"),
                           "chars": len(person["message"]), "message": person["message"]})
        print(f"outreach sender [dry run]: would send to {person['name']} ({person.get('company')}), "
              f"{len(person['message'])} chars")
        return row
    shot = g.SHOTS_DIR / f"{now.strftime('%Y%m%d-%H%M%S')}-{person['id']}.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    if args.probe:
        res = browser(browser_script(person, True, shot))
        g.log_event({"person": person["id"], "name": person["name"], "action": "probe", **res})
        print(f"outreach sender [probe]: {res.get('kind')}: {res.get('detail')}")
        return res
    g.begin(state, person, now)
    g.save_state(state)
    res = browser(browser_script(person, False, shot))
    state, out = g.apply_result(state, person, res, now, settings)
    g.save_state(state)
    try:
        if out["action"] == "sent":
            record_sent(http, person, out["kind"])
        elif out["action"] == "hold":
            record_hold(http, person, out["reason"])
    except httpx.HTTPError as exc:
        out["alert"] = True
        out["reason"] += f"; dossier update failed: {exc}"
        if out["action"] == "sent":  # LinkedIn shows Pending, so never resend this person
            state.setdefault("held", {})[person["id"]] = "sent on LinkedIn but the API update failed; mark sent by hand"
            g.save_state(state)
    g.log_event({"person": person["id"], "name": person["name"], "company": person.get("company"),
                 "url": person.get("linkedin_url"), "screenshot": res.get("screenshot"), **out})
    print(f"outreach sender: {person['name']}: {out['kind']} -> {out['action']} ({out['reason']})")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--linkedin-ok", action="store_true")
    ap.add_argument("--clear", action="store_true")
    ap.add_argument("--release", nargs="*", default=[])
    args = ap.parse_args(argv)
    settings = g.Settings.from_env()
    now = datetime.now(timezone.utc)

    if args.linkedin_ok:
        ok, why = g.linkedin_ok(g.load_state(), now)
        if not ok:
            print(f"LinkedIn steps off: {why}")
        return 0 if ok else 1
    if args.status:
        print(g.health_markdown(g.load_state(), g.read_events(), now, settings))
        return 0
    held = lock()
    if held is None:
        print("outreach sender: another run holds the lock; skipping")
        return 0
    if args.clear:
        state = g.clear(g.load_state(), args.release)
        g.save_state(state)
        g.log_event({"kind": "cleared", "action": "clear", "released": args.release, "reason": "cleared by Harsh"})
        print("outreach sender: stop switch cleared" + (f", released {args.release}" if args.release else ""))
        return 0
    cycle(args, settings, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
