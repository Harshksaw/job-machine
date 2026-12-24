// Find where a ready LinkedIn dossier is actually applied to, run by `jm-run applylinks`:
//   ego-browser nodejs < scripts/linkedin_apply_links.mjs
//
// Most dossiers from the LinkedIn sweeps only carry a linkedin.com/jobs/view link, which the
// Mac fill worker cannot fill. On the signed-in job page, "Apply on company website" links
// through linkedin.com/safety/go to the real form (Ashby, Greenhouse, Lever and so on). This
// reads that link and saves it as the dossier's apply_url, so the fill worker can take it.
// scripts/resolve_apply_urls.py covers Himalayas and embed ids; it cannot read LinkedIn.
// Reading only: it never clicks Apply, Easy Apply, Message or Connect.
// Needs ~/.jm-remote (JOB_MACHINE_API, JOB_MACHINE_API_TOKEN).

const fs = await import("node:fs/promises");
const os = await import("node:os");

const PAUSE_MS = 3000;
const env = await fs.readFile(`${os.homedir()}/.jm-remote`, "utf8");
const read = (key) => (env.match(new RegExp(`^export ${key}=(.*)$`, "m")) || [])[1]?.trim();
const API = read("JOB_MACHINE_API");
const TOKEN = read("JOB_MACHINE_API_TOKEN");
if (!API || !TOKEN) throw new Error("~/.jm-remote must set JOB_MACHINE_API and JOB_MACHINE_API_TOKEN");
const api = async (path, init = {}) => {
  const res = await fetch(`${API}${path}`, { ...init, headers: {
    Authorization: `Bearer ${TOKEN}`, "X-Job-Machine": "dashboard", "Content-Type": "application/json", ...(init.headers || {}) } });
  return { ok: res.ok, body: await res.json().catch(() => ({})) };
};

// Drop the tracking parameters LinkedIn adds; keep everything the form itself needs.
function cleanUrl(raw) {
  try {
    const u = new URL(raw);
    for (const k of [...u.searchParams.keys()]) if (/^utm_|^src$|^source$|^ref$/i.test(k)) u.searchParams.delete(k);
    return u.toString();
  } catch { return raw; }
}

const NAME = "linkedin apply links";
const entry = (await listTaskSpaces()).find((s) => s.name === NAME);
const task = !entry
  ? await createTaskSpace(NAME)
  : entry.ownership === "user"
    ? await claimTaskSpace(NAME)
    : entry.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(NAME)
      : await useTaskSpace(NAME);
const page = task.page("p1");

const onLinkedIn = (u) => /linkedin\.com/.test(u || "");
const jobs = await api("/api/jobs");
const todo = (Array.isArray(jobs.body) ? jobs.body : []).filter((j) =>
  j.status === "ready" && /linkedin\.com\/jobs\/view\/\d+/.test(j.job_url || "")
  && (!(j.apply_url || "").trim() || onLinkedIn(j.apply_url)));
const totals = { checked: 0, linked: 0, easy_apply: 0, closed: 0, none: 0 };
for (const j of todo) {
  totals.checked += 1;
  await new Promise((r) => setTimeout(r, PAUSE_MS));
  await page.goto(j.job_url);
  await page.waitForFunction(() => /About the job|No longer accepting/i.test(document.body.innerText), undefined, { timeout: 20000 }).catch(() => {});
  const found = await page.evaluate(() => {
    if (/No longer accepting applications/i.test(document.body.innerText)) return { kind: "closed" };
    const links = [...document.querySelectorAll("a, button")];
    const out = links.find((e) => /apply on company website/i.test(e.getAttribute("aria-label") || ""));
    if (out && out.getAttribute("href")) return { kind: "external", href: out.getAttribute("href") };
    if (links.some((e) => /^\s*easy apply\b/i.test((e.innerText || e.getAttribute("aria-label") || "").trim()))) return { kind: "easy" };
    return { kind: "none" };
  });
  if (found.kind === "external") {
    let target = found.href;
    try { const u = new URL(target, "https://www.linkedin.com"); target = u.searchParams.get("url") || u.toString(); } catch {}
    // Short links (grnh.se and the like) hide the form host the fill worker matches on.
    if (/^https?:\/\/(?:grnh\.se|lnkd\.in|bit\.ly|tinyurl\.com)\//i.test(target)) {
      try { target = (await fetch(target, { redirect: "follow", signal: AbortSignal.timeout(20000) })).url || target; } catch {}
    }
    target = cleanUrl(target);
    const patched = await api(`/api/jobs/${j.id}?session=linkedin%20apply%20links`, { method: "PATCH", body: JSON.stringify({ apply_url: target }) });
    if (patched.ok) { totals.linked += 1; console.log(`  ${j.company}: ${new URL(target).host}`); }
  } else if (found.kind === "easy") {
    totals.easy_apply += 1; console.log(`  ${j.company}: LinkedIn Easy Apply`);
  } else if (found.kind === "closed") {
    totals.closed += 1; console.log(`  ${j.company}: no longer accepting applications`);
  } else {
    totals.none += 1; console.log(`  ${j.company}: no apply button found`);
  }
}
await task.finish({ keep: [] }).catch(() => {});
console.log(`apply links done: ${JSON.stringify(totals)}`);
