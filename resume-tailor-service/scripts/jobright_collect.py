"""Collect jobs from Harsh's Jobright recommended feed, plus Jobright search for the newest remote
postings, in Ego Lite, and capture the good ones.

Run by step 7 of scripts/mac-autonomous-loop.sh, which calls it every cycle; the script paces
itself (one run every JM_JOBRIGHT_INTERVAL_H hours, at most JM_JOBRIGHT_DAILY_CAP new dossiers a
day). It reads only: the feed, and search result pages opened by URL (JM_JOBRIGHT_SEARCH=0 turns
search off, JM_JOBRIGHT_QUERIES lists the queries). It never changes his Jobright filters, never
applies, never clicks Apply. Search results go through the same rules and the same daily cap as feed
items, which live in app/jobright.py, all tested.

  .venv/bin/python scripts/jobright_collect.py --dry-run    read Jobright, log what it would capture
  .venv/bin/python scripts/jobright_collect.py              read Jobright, capture up to the cap
  .venv/bin/python scripts/jobright_collect.py --force      ignore the interval (not the cap or a stop)
  .venv/bin/python scripts/jobright_collect.py --from-file logs/jobright-raw-last.json --dry-run
                                                            replay a saved dump, no browser
  .venv/bin/python scripts/jobright_collect.py --status     cap, last run, stop flag
  .venv/bin/python scripts/jobright_collect.py --clear      after Harsh signed in or solved a CAPTCHA

Captured listings are staged with POST /api/research (source "jobright") and promoted to
`discovered` dossiers, the way auto_capture does, then the VPS reconciler is kicked so it
researches them. Logs: logs/jobright-collector.jsonl, logs/jobright-last.json (every decision),
logs/jobright-raw-last.json (what the browser saw), logs/jobright-state.json.

Needs JOB_MACHINE_API and JOB_MACHINE_API_TOKEN (sourced from ~/.jm-remote by the loop; read
from that file when they are not set).
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))

import httpx  # noqa: E402

from app import jobright as jb  # noqa: E402

SPACE = "jobright collector"
EGO_TIMEOUT = 900

# Browser part. Runs inside `ego-browser nodejs`. Reads the feed through Jobright's own JSON
# first (the feed API the web app calls, then __NEXT_DATA__), cards only as a last resort; job
# pages through page.fetch with his cookies. Writes everything it saw to DUMP and prints one
# RESULT line. Endpoint paths and selectors are guesses until the first live run.
JS = r"""
const DUMP = __DUMP__;
const MAX = __MAX__;
const KNOWN = new Set(__KNOWN__);
const SHOT = __SHOT__;
const SEARCH = __SEARCH__;
const BASE = "https://jobright.ai";
const FEED_PAGE = `${BASE}/jobs/recommend`;
const FEED_APIS = [
  (pos) => `/swan/recommend/list/jobs?refresh=${pos === 0}&sortCondition=0&position=${pos}&count=20`,
  (pos) => `/swan/recommend/list/jobs?position=${pos}&count=20`,
];
const FEED_PAGES = 12;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const jitter = (a, b) => a + Math.floor(Math.random() * (b - a));
const fs = await import("node:fs/promises");
const out = { kind: "error", detail: "", counts: {} };
const dump = { collected_at: new Date().toISOString(), feed_page: FEED_PAGE, feed_api: [], next_data: null,
  cards: [], searches: [], details: {}, resolved: {}, errors: [] };
const err = (where, e) => dump.errors.push(`${where}: ${String((e && e.message) || e).slice(0, 200)}`);
let task, page, keep = [];

const isJob = (o) => o && typeof o === "object" && (o.jobId || (o.id && (o.jobTitle || o.title)));
function jobIds(obj, acc = new Set(), depth = 0) {
  if (!obj || typeof obj !== "object" || depth > 40) return acc;
  if (obj.jobResult && isJob(obj.jobResult)) { acc.add(String(obj.jobResult.jobId || obj.jobResult.id)); return acc; }
  if (isJob(obj) && (obj.jobTitle || obj.title)) { acc.add(String(obj.jobId || obj.id)); return acc; }
  for (const v of Array.isArray(obj) ? obj : Object.values(obj)) jobIds(v, acc, depth + 1);
  return acc;
}
function jobLinks(obj, id, acc = [], depth = 0) {
  if (!obj || typeof obj !== "object" || depth > 40) return acc;
  const j = obj.jobResult && isJob(obj.jobResult) ? obj.jobResult : obj;
  if (isJob(j) && String(j.jobId || j.id) === id) {
    for (const k of ["originalUrl", "applyLink", "applyUrl", "externalApplyUrl", "externalUrl", "sourceUrl"])
      if (typeof j[k] === "string" && j[k].startsWith("http")) acc.push(j[k]);
    return acc;
  }
  for (const v of Array.isArray(obj) ? obj : Object.values(obj)) jobLinks(v, id, acc, depth + 1);
  return acc;
}
const blockers = () => page.evaluate(() => {
  const u = location.href; const t = ((document.body && document.body.innerText) || "").slice(0, 5000);
  if (/captcha|challenge|cf_chl/i.test(u) || /verify you are (a )?human|just a moment|are you a robot|security check/i.test(t)
      || document.querySelector('iframe[src*="challenges.cloudflare"], iframe[src*="hcaptcha"], iframe[src*="recaptcha"], #challenge-form')) return "captcha";
  if (/\/(login|signin|sign-in|signup|sign-up|auth)(\/|$|\?)/i.test(location.pathname)) return "login";
  const jobs = document.querySelector('a[href*="/jobs/info/"]');
  const wall = /sign in to (see|view|continue)|log in to (see|view|continue)|sign up to see|create (a free )?account to/i.test(t);
  const signInOnly = [...document.querySelectorAll("button, a")].some((e) => /^(sign in|log in)$/i.test((e.innerText || "").trim()));
  if (!jobs && (wall || signInOnly)) return "login";
  return "";
});
// Search: the paging parameter of a search API URL the web app itself called, if it has one.
const pagerOf = (u) => {
  try {
    const url = new URL(u, BASE);
    for (const k of ["position", "offset", "start", "from"]) if (url.searchParams.has(k)) return { url, k, step: "found" };
    for (const k of ["page", "pageNum", "pageNo", "pageNumber"]) if (url.searchParams.has(k)) return { url, k, step: 1 };
  } catch {}
  return null;
};
const relative = (u) => { try { const x = new URL(u, BASE); return x.origin === BASE ? x.pathname + x.search : ""; } catch { return ""; } };
const SKIP_API = /track|log|event|click|apply|save|collect|analytic|report|recommend\/list\/jobs/i;
const loginJson = (status, body) => status === 401 || status === 403
  || (body && body.success === false && /login|logged|auth|token|unauthor/i.test(JSON.stringify(body).slice(0, 400)));

try {
  const entry = (await listTaskSpaces()).find((s) => s.name === "__SPACE__");
  task = !entry ? await createTaskSpace("__SPACE__")
    : entry.ownership === "user" ? await claimTaskSpace("__SPACE__")
    : entry.ownership === "agentDelegatedToUser" ? await takeOverTaskSpace("__SPACE__")
    : await useTaskSpace("__SPACE__");
  page = task.page("p1");
  try { await page.goto(FEED_PAGE, { timeout: 45000 }); }
  catch (e) { if (!/navigation committed|timed out|timeout/i.test(String((e && e.message) || e))) throw e; }
  await page.waitForFunction(() => document.querySelector('a[href*="/jobs/info/"]') || document.getElementById("__NEXT_DATA__")
    || /sign in|log in|verify you are|just a moment/i.test((document.body && document.body.innerText) || ""), undefined, { timeout: 25000 }).catch(() => {});
  let b = await blockers();
  if (b) throw { kind: b, detail: `on the feed page (${await page.url()})` };

  // 1. The feed API the web app itself calls, with his cookies. Saved filters apply server side.
  const ids = new Set();
  for (const make of FEED_APIS) {
    let got = 0;
    // Pages past the ones already decided are read too, so a feed whose top is all known still
    // yields new listings; the count that stops the loop is listings not seen before.
    const unseen = () => [...ids].filter((id) => !KNOWN.has(String(id))).length;
    for (let p = 0, pos = 0; p < FEED_PAGES && unseen() < MAX * 3; p++) {
      const path = make(pos);
      try {
        const res = await page.fetch(path, { timeout: 20000, headers: { accept: "application/json" } });
        let body = null; try { body = JSON.parse(res.body); } catch {}
        if (loginJson(res.status, body)) throw { kind: "login", detail: `feed API answered ${res.status}` };
        if (!body) { err(`feed api ${path}`, `status ${res.status}, not JSON`); break; }
        dump.feed_api.push({ url: path, status: res.status, json: body });
        const found = [...jobIds(body)];
        const fresh = found.filter((id) => !ids.has(id));
        fresh.forEach((id) => ids.add(id));
        got += fresh.length;
        if (!fresh.length) break;
        pos += found.length;
      } catch (e) { if (e && e.kind) throw e; err(`feed api ${path}`, e); break; }
      await sleep(jitter(1500, 3500));
    }
    if (got) break;
  }
  // 2. Data the page shipped with, then 3. the cards on screen.
  try {
    const nd = await page.evaluate(() => (document.getElementById("__NEXT_DATA__") || {}).textContent || "");
    if (nd) { dump.next_data = JSON.parse(nd).props || null; jobIds(dump.next_data).forEach((id) => ids.add(id)); }
  } catch (e) { err("feed __NEXT_DATA__", e); }
  if (!ids.size) {
    try {
      await page.mouse.move(700, 500);
      for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, jitter(700, 1100), { label: "scroll the job feed" }); await sleep(jitter(1200, 2200)); }
      dump.cards = await page.evaluate(() => [...document.querySelectorAll('a[href*="/jobs/info/"]')].map((a) => {
        const box = a.closest('[class*="card" i], [class*="item" i], li, article') || a;
        return { href: a.href, id: (a.href.match(/\/jobs\/info\/([A-Za-z0-9_-]+)/) || [])[1] || "",
          lines: (box.innerText || "").split("\n").map((s) => s.trim()).filter(Boolean).slice(0, 25) };
      }));
      dump.cards.forEach((c) => c.id && ids.add(c.id));
      if (!dump.cards.length) err("feed cards", 'no a[href*="/jobs/info/"] on the feed page');
    } catch (e) { err("feed cards", e); }
  }
  const feedIds = new Set(ids);
  out.counts.feed = feedIds.size;

  // 3b. Read only search for the newest remote postings. The page is opened with a query in its
  // URL (no filter control is touched, nothing saved). Its own JSON is found from the requests
  // the page made, then __NEXT_DATA__, then cards. A few pages per run, a few seconds apart.
  const searchIds = new Set();
  if (SEARCH.enabled) {
    let budget = SEARCH.pages_total;
    for (const q of SEARCH.queries) {
      if (budget <= 0) break;
      const s = { query: q, url: SEARCH.url.split("{q}").join(encodeURIComponent(q)), api: [], next_data: null, cards: [], resource_urls: [] };
      dump.searches.push(s);
      try {
        await sleep(jitter(2500, 5000));
        try { await page.goto(s.url, { timeout: 45000 }); }
        catch (e) { if (!/navigation committed|timed out|timeout/i.test(String((e && e.message) || e))) throw e; }
        await page.waitForFunction(() => document.querySelector('a[href*="/jobs/info/"]') || document.getElementById("__NEXT_DATA__")
          || /sign in|log in|verify you are|just a moment|no (more )?(jobs|results)/i.test((document.body && document.body.innerText) || ""), undefined, { timeout: 25000 }).catch(() => {});
        await sleep(jitter(1500, 2500));
        budget -= 1;
        const wall = await blockers();
        if (wall) throw { kind: wall, detail: `on the search page for "${q}" (${await page.url()})` };
        // The search the page itself ran: its filters are in __NEXT_DATA__ (pageProps.searchQuery) and
        // its request URL in the resource timings (2026-12-31: /swan/recommend/search?searchType=
        // job_title&refresh=true&count=10&position=0&sortCondition=0). The page loads results
        // client side, so the request is repeated here, as a POST of that same query first (the
        // way the app sends it, unconfirmed), then as a GET, and paged with its own position.
        try {
          const nd = await page.evaluate(() => (document.getElementById("__NEXT_DATA__") || {}).textContent || "");
          if (nd) { s.next_data = JSON.parse(nd).props || null; jobIds(s.next_data).forEach((id) => searchIds.add(id)); }
        } catch (e) { err(`search "${q}" __NEXT_DATA__`, e); }
        const sq = (((s.next_data || {}).pageProps || {}).searchQuery) || null;
        let urls = [];
        try { urls = await page.evaluate(() => performance.getEntriesByType("resource").map((e) => e.name).filter((n) => /\/swan\//.test(n))); }
        catch (e) { err(`search "${q}" resource urls`, e); }
        s.resource_urls = [...new Set(urls)].slice(0, 60).map((u) => relative(u) || u);
        const rank = (u) => (/\/swan\/recommend\/search/.test(u) ? 0 : /search/i.test(u) ? 1 : 2);
        const cands = [...new Set(urls)].filter((u) => !SKIP_API.test(u) && /\/swan\/(recommend|search|job)/i.test(u))
          .sort((x, y) => rank(x) - rank(y)).slice(0, 4);
        const call = async (path, att) => {
          const res = await page.fetch(path, { timeout: 20000, method: att.method, headers: { accept: "application/json", "content-type": "application/json" },
            ...(att.body ? { body: att.body } : {}) });
          let body = null; try { body = JSON.parse(res.body); } catch {}
          if (loginJson(res.status, body)) throw { kind: "login", detail: `search API answered ${res.status}` };
          (s.attempts = s.attempts || []).push({ path, method: att.method, status: res.status, head: String(res.body || "").slice(0, 160) });
          return { body, found: body ? [...jobIds(body)] : [] };
        };
        let used = null;
        for (const u of cands) {
          const path = relative(u);
          if (!path) continue;
          const attempts = [...(SEARCH.body ? [{ method: "POST", body: JSON.stringify(SEARCH.body) }] : []),
            ...(sq ? [{ method: "POST", body: JSON.stringify(sq) }] : []), { method: "GET" }];
          for (const att of attempts) {
            try {
              const r = await call(path, att);
              if (!r.found.length) continue;
              s.api.push({ url: path, method: att.method, status: 200, json: r.body });
              r.found.forEach((id) => searchIds.add(id));
              used = { path, att, found: r.found.length };
              break;
            } catch (e) { if (e && e.kind) throw e; err(`search "${q}" ${att.method} ${path}`, e); }
            await sleep(jitter(800, 1600));
          }
          if (used) break;
        }
        // More pages of the same call, only with a paging parameter and budget left.
        const pager = used && pagerOf(used.path);
        let seen = used ? used.found : 0;
        for (let n = 1; pager && n < SEARCH.pages && budget > 0; n++) {
          pager.url.searchParams.set(pager.k, String((Number(pager.url.searchParams.get(pager.k)) || 0) + (pager.step === 1 ? 1 : seen)));
          const path = pager.url.pathname + pager.url.search;
          await sleep(jitter(2500, 4500));
          budget -= 1;
          try {
            const r = await call(path, used.att);
            const fresh = r.found.filter((id) => !searchIds.has(id));
            if (!fresh.length) break;
            s.api.push({ url: path, method: used.att.method, status: 200, json: r.body });
            fresh.forEach((id) => searchIds.add(id));
            seen = r.found.length;
          } catch (e) { if (e && e.kind) throw e; err(`search "${q}" page ${n + 1}`, e); break; }
        }
        if (!s.api.length && !(s.next_data && jobIds(s.next_data).size)) {
          try {
            await page.mouse.move(700, 500);
            await page.mouse.wheel(0, jitter(700, 1100), { label: "scroll the search results" });
            await sleep(jitter(1200, 2200));
            s.cards = await page.evaluate(() => [...document.querySelectorAll('a[href*="/jobs/info/"]')].map((a) => {
              const box = a.closest('[class*="card" i], [class*="item" i], li, article') || a;
              return { href: a.href, id: (a.href.match(/\/jobs\/info\/([A-Za-z0-9_-]+)/) || [])[1] || "",
                lines: (box.innerText || "").split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 25) };
            }));
            s.cards.forEach((c) => c.id && searchIds.add(c.id));
            if (!s.cards.length) {
              err(`search "${q}" cards`, 'no a[href*="/jobs/info/"] on the search page');
              s.text = await page.evaluate(() => ((document.body && document.body.innerText) || "").slice(0, 1500));
              s.hrefs = await page.evaluate(() => [...document.querySelectorAll("a[href]")].map((a) => a.getAttribute("href")).filter((h) => /job/i.test(h)).slice(0, 15));
            }
          } catch (e) { err(`search "${q}" cards`, e); }
        }
      } catch (e) { if (e && e.kind) throw e; err(`search "${q}"`, e); }
    }
    searchIds.forEach((id) => ids.add(id));
  }
  out.counts.search = searchIds.size;

  // 4. Job pages: full description and the apply link, a few seconds apart. Half the budget
  // goes to search finds first, so a busy feed cannot starve them.
  let fetched = 0;
  const newSearch = [...searchIds].filter((id) => !feedIds.has(id) && !KNOWN.has(id));
  const newFeed = [...feedIds].filter((id) => !KNOWN.has(id));
  const quota = Math.min(newSearch.length, Math.floor(MAX / 2));
  const queue = [...newSearch.slice(0, quota), ...newFeed.slice(0, MAX - quota)];
  queue.push(...newSearch.slice(quota, quota + (MAX - queue.length)));
  for (const id of queue) {
    fetched += 1;
    await sleep(jitter(2000, 4500));
    const d = { status: 0, page_props: null, flight: "", text: "" };
    try {
      const res = await page.fetch(`/jobs/info/${id}`, { timeout: 25000 });
      d.status = res.status;
      if (res.status === 401 || res.status === 403 || /\/(login|signin|sign-in)/i.test(res.url || "")) throw { kind: "login", detail: `job page answered ${res.status}` };
      if (/verify you are (a )?human|cf_chl|challenges\.cloudflare/i.test((res.body || "").slice(0, 20000))) throw { kind: "captcha", detail: "challenge on a job page" };
      const m = (res.body || "").match(/<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)<\/script>/);
      if (m) { try { d.page_props = JSON.parse(m[1]).props?.pageProps ?? null; } catch (e) { err(`job ${id} __NEXT_DATA__`, e); } }
      if (!d.page_props) {
        d.flight = [...(res.body || "").matchAll(/self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)/g)]
          .map((x) => { try { return JSON.parse(x[1]); } catch { return ""; } }).join("").slice(0, 600000);
      }
      if (!d.page_props && !d.flight) {
        d.text = (res.body || "").replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/gi, " ").replace(/<[^>]+>/g, "\n")
          .replace(/\n\s*\n+/g, "\n").slice(0, 20000);
        err(`job ${id}`, "no __NEXT_DATA__ or flight data on the job page");
      }
    } catch (e) { if (e && e.kind) throw e; err(`job ${id}`, e); }
    dump.details[id] = d;
    // 5. A Jobright apply link: follow its redirect (no cookies) to the employer's own page.
    const links = [...jobLinks(d.page_props, id), ...jobLinks(dump.feed_api, id)].filter((u) => /jobright\.ai/i.test(u));
    for (const link of links.slice(0, 2)) {
      try {
        const r = await fetch(link, { redirect: "manual", signal: AbortSignal.timeout(10000) });
        const to = r.headers.get("location");
        if (to && /^https?:/i.test(to) && !/jobright\.ai/i.test(to)) { dump.resolved[id] = to; break; }
      } catch (e) { err(`resolve ${id}`, e); }
    }
  }
  out.counts.details = fetched;
  out.counts.errors = dump.errors.length;
  if (!ids.size) {
    b = await blockers();
    if (b) throw { kind: b, detail: "no jobs and a wall on the feed page" };
    const t = await page.evaluate(() => ((document.body && document.body.innerText) || "").slice(0, 3000));
    if (dump.errors.length || !/no (more )?(jobs|matches|results)|nothing (here|yet)/i.test(t)) {
      out.kind = "selector"; out.detail = "no jobs found through the feed API, __NEXT_DATA__ or cards";
    } else { out.kind = "empty"; out.detail = "the feed is empty"; }
  } else { out.kind = "ok"; out.detail = `${feedIds.size} jobs in the feed, ${searchIds.size} from search, ${fetched} job pages read`; }
} catch (e) {
  if (e && e.kind) { out.kind = e.kind; out.detail = e.detail || ""; }
  else { out.kind = "error"; out.detail = String((e && e.message) || e).slice(0, 200); }
}
try { await fs.writeFile(DUMP, JSON.stringify(dump)); } catch (e) { out.detail += ` (dump not written: ${e})`; }
if (!["ok", "empty"].includes(out.kind) && page) { try { out.screenshot = await page.screenshot({ path: SHOT }); } catch {} }
if (["captcha", "login"].includes(out.kind)) keep = ["p1"];
try { if (task) await task.finish({ keep }); } catch {}
console.log("RESULT" + JSON.stringify(out));
"""


def search_config(settings: jb.Settings | None, env: dict | None = None) -> dict:
    """What the browser part needs to run the read only search; disabled when settings are off."""
    if settings is None or not settings.search:
        return {"enabled": False, "queries": [], "pages": 1, "pages_total": 0, "url": jb.SEARCH_URL}
    env = os.environ if env is None else env
    url = (env.get("JM_JOBRIGHT_SEARCH_URL") or "").strip()
    if not url.startswith("https://jobright.ai/") or "{q}" not in url:
        url = jb.SEARCH_URL
    pages = settings.search_pages
    total = len(settings.queries) + (pages - 1) * 2  # one page per query, plus a couple of second pages
    # Harsh's own Jobright filter, as the app sends it to /swan/recommend/search (pasted 2026-12-31).
    body = None
    fpath = Path(env.get("JM_JOBRIGHT_FILTER") or Path.home() / ".jm-jobright-filter.json")
    try:
        body = json.loads(fpath.read_text())
    except (OSError, ValueError):
        body = None
    return {"enabled": True, "queries": list(settings.queries), "pages": pages, "pages_total": total, "url": url, "body": body}


def browser_script(dump: Path, max_jobs: int, known: list[str], shot: Path, search: dict | None = None) -> str:
    return (JS.replace("__DUMP__", json.dumps(str(dump)))
              .replace("__SEARCH__", json.dumps(search or search_config(None)))
              .replace("__MAX__", str(int(max_jobs)))
              .replace("__KNOWN__", json.dumps(sorted(known)))
              .replace("__SHOT__", json.dumps(str(shot)))
              .replace("__SPACE__", SPACE))


def parse_result(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        if line.startswith("RESULT"):
            try:
                return json.loads(line[6:])
            except ValueError:
                break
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


def _remote_env() -> dict:
    env = {k: os.environ.get(k, "") for k in ("JOB_MACHINE_API", "JOB_MACHINE_API_TOKEN")}
    if not env["JOB_MACHINE_API"]:
        try:
            text = (Path.home() / ".jm-remote").read_text(encoding="utf-8")
        except OSError:
            text = ""
        for key in env:
            found = re.search(rf"^export {key}=(.*)$", text, re.M)
            if found:
                env[key] = found.group(1).strip().strip("'\"")
    return env


def api() -> httpx.Client:
    env = _remote_env()
    if not env["JOB_MACHINE_API"]:
        raise KeyError("JOB_MACHINE_API is not set and ~/.jm-remote has none")
    headers = {"Authorization": f"Bearer {env['JOB_MACHINE_API_TOKEN']}", "X-Job-Machine": "dashboard"}
    return httpx.Client(base_url=env["JOB_MACHINE_API"], headers=headers, timeout=180)


def lock():
    jb.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(jb.LOG_DIR / ".jobright-collector.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return fh


def capture(http: httpx.Client, job: dict, session: str) -> dict:
    """Stage one listing and promote it to a discovered dossier. Returns what happened."""
    res = http.post("/api/research", json=jb.research_body(job, session))
    res.raise_for_status()
    out = res.json()
    item = out.get("item") or {}
    if item.get("tracked_dossier"):
        return {"result": "already a dossier", "dossier_id": item["tracked_dossier"]}
    if not out.get("created"):
        return {"result": "already staged"}
    if item.get("tier") not in {"A", "A2"}:
        return {"result": f"staged only (server tier {item.get('tier')})"}
    promoted = http.post(f"/api/research/{item['id']}/promote")
    promoted.raise_for_status()
    dossier = promoted.json().get("dossier_id")
    if dossier and job.get("apply_url"):
        http.patch(f"/api/jobs/{dossier}", params={"session": session}, json={"apply_url": job["apply_url"]})
    return {"result": "captured", "dossier_id": dossier}


def kick_research(http: httpx.Client) -> None:
    """The reconciler researches new discovered dossiers, as after the LinkedIn sweep."""
    try:
        http.post("/api/pipeline/reconciler/run", json={"dry_run": False}, timeout=30)
    except httpx.HTTPError:
        pass


def source_counts(decisions: list[dict], source: str) -> dict:
    """Listings seen, to capture and dropped for one source, for the jsonl line."""
    mine = [d for d in decisions if d["job"].get("source", "feed") == source]
    return {"seen": len(mine), "capture": sum(d["action"] == "capture" for d in mine),
            "dropped": sum(d["action"] == "drop" for d in mine),
            "over_cap": sum(d["action"] == "over_cap" for d in mine)}


def cycle(args, settings: jb.Settings, now: datetime, http_factory=api, browser=run_browser) -> dict:
    state = jb.load_state()
    session = f"jobright {now.astimezone().strftime('%Y-%m-%d')}"
    if not args.from_file:
        ok, why = jb.may_run(state, now, settings)
        if not ok and not (args.force and "not due" in why):
            print(f"jobright collector: skip ({why})")
            return {"action": "wait", "reason": why}
    try:
        http = http_factory()
        dossiers = http.get("/api/jobs").json()
        if not isinstance(dossiers, list):
            raise ValueError("GET /api/jobs did not return a list")
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        row = jb.log_event({"kind": "api_down", "action": "skip", "alert": True, "reason": str(exc)[:200]})
        print(f"jobright collector: API unreachable ({exc}); not opening Jobright without dedupe")
        return row

    cap = jb.cap_left(state, now, settings)
    index = jb.DossierIndex.build(dossiers)
    if args.from_file:
        res = {"kind": "ok", "detail": f"replayed {args.from_file}"}
        dump_path = Path(args.from_file)
    else:
        dump_path = jb.DUMP_PATH
        shot = jb.SHOTS_DIR / f"{now.strftime('%Y%m%d-%H%M%S')}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        known = set(state.get("seen_ids") or []) | index.jobright_ids
        res = browser(browser_script(dump_path, min(settings.per_run, max(cap, 1) * 2), sorted(known), shot,
                                     search_config(settings)))

    kind = res.get("kind")
    if kind in jb.STOP:
        if not args.dry_run:
            state = jb.block(state, kind, res.get("detail", ""), now, settings)
            jb.save_state(state)
        reason = "needs Harsh login" if kind == "login" else "CAPTCHA on Jobright, needs Harsh"
        row = jb.log_event({"kind": kind, "action": "stop", "alert": True, "reason": reason,
                            "detail": res.get("detail"), "screenshot": res.get("screenshot"), "dry_run": bool(args.dry_run)})
        print(f"jobright collector: {reason} ({res.get('detail')}). Stopped; the Ego Lite tab is left open. "
              "Run --clear once it is fixed.")
        return row
    if kind in jb.INFRA:
        row = jb.log_event({"kind": kind, "action": "skip", "reason": res.get("detail", "")})
        print(f"jobright collector: {kind}: {res.get('detail')}")
        return row

    try:
        dump = json.loads(dump_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        dump = {}
        res = {"kind": "selector", "detail": f"dump unreadable: {exc}"}
        kind = "selector"
    jobs = jb.jobs_from_dump(dump, now)
    if kind == "selector" or (kind == "ok" and not jobs):
        state["selector_streak"] = state.get("selector_streak", 0) + 1
        jb.log_event({"kind": "selector", "action": "alert" if state["selector_streak"] >= jb.SELECTOR_ALERT_STREAK else "log",
                      "alert": state["selector_streak"] >= jb.SELECTOR_ALERT_STREAK, "reason": res.get("detail", ""),
                      "errors": (dump.get("errors") or [])[:20], "screenshot": res.get("screenshot")})
        print(f"jobright collector: layout problem ({res.get('detail')}); errors: {(dump.get('errors') or [])[:5]}")
    elif kind == "ok":
        state["selector_streak"] = 0

    decisions = jb.plan(jobs, dossiers, now, settings, cap=cap, seen_ids=set(state.get("seen_ids") or []))
    captured, results = 0, []
    if not args.dry_run:
        for d in decisions:
            if d["action"] != "capture":
                continue
            try:
                d["outcome"] = capture(http, d["job"], session)
            except httpx.HTTPError as exc:
                d["outcome"] = {"result": f"api error: {str(exc)[:120]}"}
            captured += int(d["outcome"]["result"] == "captured")
            results.append(d["outcome"]["result"])
        if captured:
            kick_research(http)

    for d in decisions:
        j = d["job"]
        if d["action"] == "capture":
            what = d.get("outcome", {}).get("result", "would capture")
            print(f"  {what}: {j['company']} | {j['role']} | {j['location']} | match {j.get('match_score')} | "
                  f"{j.get('apply_url') or 'apply link not resolved'}")
    counts = Counter(d["action"] for d in decisions)
    reasons = Counter(d["reason"] for d in decisions if d["action"] == "drop")
    sources = {name: source_counts(decisions, name) for name in ("feed", "search")}
    summary = {"kind": kind, "action": "dry_run" if args.dry_run else "run",
               "feed": sources["feed"]["seen"], "search": sources["search"]["seen"], "sources": sources,
               "search_queries": len(dump.get("searches") or []),
               "capture": counts.get("capture", 0), "captured": captured, "dropped": counts.get("drop", 0),
               "over_cap": counts.get("over_cap", 0), "drop_reasons": dict(reasons.most_common()),
               "results": dict(Counter(results)), "errors": len(dump.get("errors") or [])}
    jb.LAST_PATH.parent.mkdir(parents=True, exist_ok=True)
    jb.LAST_PATH.write_text(json.dumps([{**{k: v for k, v in d["job"].items() if k != "jd_text"},
                                         "jd_chars": len(d["job"].get("jd_text") or ""), "action": d["action"],
                                         "reason": d["reason"], "outcome": d.get("outcome")} for d in decisions],
                                       indent=1), encoding="utf-8")
    # A live run counts against the cap and remembers settled ids. A dry run against Jobright
    # only moves the interval, so it never hammers the site; a dry replay changes nothing.
    if not args.dry_run:
        settled = [d["job"]["jobright_id"] for d in decisions if jb.settled(d)]
        jb.save_state(jb.record_run(state, now, captured=captured, seen=settled))
    elif not args.from_file:
        jb.save_state(jb.record_run(state, now))
    jb.log_event(summary)
    label = "[dry run] would capture" if args.dry_run else "captured"
    print(f"jobright collector{' [dry run]' if args.dry_run else ''}: {sources['feed']['seen']} in feed, "
          f"{sources['search']['seen']} from search (capture {sources['feed']['capture']} feed, "
          f"{sources['search']['capture']} search), "
          f"{label} {summary['capture'] if args.dry_run else captured}, dropped {summary['dropped']}, "
          f"over cap {summary['over_cap']}; top reasons {dict(reasons.most_common(4))}")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--from-file")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--clear", action="store_true")
    args = ap.parse_args(argv)
    settings = jb.Settings.from_env()
    now = datetime.now(timezone.utc)
    if args.status:
        print(jb.status_text(jb.load_state(), now, settings))
        return 0
    held = lock()
    if held is None:
        print("jobright collector: another run holds the lock; skipping")
        return 0
    if args.clear:
        jb.save_state(jb.clear(jb.load_state()))
        jb.log_event({"kind": "cleared", "action": "clear", "reason": "cleared by Harsh"})
        print("jobright collector: stop flag cleared")
        return 0
    cycle(args, settings, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
