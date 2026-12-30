// LinkedIn job sweep in the logged-in Ego Lite browser, run by `jm-run linkedin` on the Mac:
//   ego-browser nodejs < scripts/linkedin_browser_sweep.mjs
//
// Reads the search results only: no apply, no message, no connect. A few searches at a human
// pace (one page each, a pause between them), so the account looks like a person browsing.
// Each card becomes a Research queue row on the server (POST /api/research), which dedupes
// against what is already tracked; auto_capture then promotes clear fits as it does for every
// other source. Needs ~/.jm-remote (JOB_MACHINE_API, JOB_MACHINE_API_TOKEN).
//
// LinkedIn's search takes plain language. It defaults to the viewer's own country (Canada),
// so every query names a place: he targets remote roles outside Canada (AGENTS.md).

const fs = await import("node:fs/promises");
const os = await import("node:os");

// Harsh targets remote roles in the US (2026-12-23): US searches, plus a couple open to anywhere.
const US = ["entry level software engineer", "junior full stack developer", "backend engineer",
  "AI engineer", "new grad software engineer", "junior software engineer", "full stack engineer",
  "software engineer I", "python developer"];
const ELSEWHERE = ["junior software engineer", "AI engineer"];
const QUERIES = [
  ...US.map((q) => `${q} remote jobs in United States posted in the past week`),
  ...ELSEWHERE.map((q) => `${q} remote jobs anywhere in the world posted in the past week`),
];
const PAUSE_MS = 6000;
// Staffing firms and job aggregators repost other companies' roles.
const AGGREGATOR = /remote hunter|taskverse|talentally|sotalent|jobot|dice\b|crossover|hire ?with|recruit|staffing|talent (?:group|partners|solutions)|jobs? ?(?:board|list)|torentify|jobgether|talenthop|joinrs|ampcus|raas infotek|pro integrate|strategic employment|alois|synthires|crossing hurdles/i;
const CARD = "div[role=button][componentkey^='job-card-component-ref-']";
// Full descriptions come from LinkedIn's public posting page, fetched here on the Mac: the
// server shares one cloud IP that LinkedIn answers with 429, so its research runs found none.
const JD_PAUSE_MS = 1500;
const JD_MIN_CHARS = 80;
const BACKFILL_LIMIT = 40;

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

const queued = await api("/api/research");
const knownUrls = new Set(((queued.body.items || queued.body) || []).map((i) => i.url));

const NAME = "linkedin job sweep";
const entry = (await listTaskSpaces()).find((s) => s.name === NAME);
const task = !entry
  ? await createTaskSpace(NAME)
  : entry.ownership === "user"
    ? await claimTaskSpace(NAME)
    : entry.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(NAME)
      : await useTaskSpace(NAME);
const page = task.page("p1");

// When the public page answers 429, read the description off the logged-in job page instead:
// slower (a page load each), but it is the signed-in view a person would see.
const PAGE_PAUSE_MS = 3000;
const SECTION_END = /\n(About the company|Meet the hiring team|Set alert for similar jobs|Seniority level|Show less|More jobs)\b/;
async function pageJd(jobId) {
  await new Promise((r) => setTimeout(r, PAGE_PAUSE_MS));
  await page.goto(`https://www.linkedin.com/jobs/view/${jobId}/`);
  const found = await page.waitForFunction(() => /About the job/i.test(document.body.innerText), undefined, { timeout: 20000 })
    .then(() => true, () => false);
  if (!found) return "";
  const text = await page.evaluate(() => document.body.innerText);
  const start = text.search(/About the job/i);
  const body = text.slice(start).replace(/^About the job\s*/i, "");
  const end = body.search(SECTION_END);
  return (end > 0 ? body.slice(0, end) : body).trim().slice(0, 12000);
}

let jdBlocked = false;
async function fetchJd(jobId) {
  if (jdBlocked) return pageJd(jobId);
  await new Promise((r) => setTimeout(r, JD_PAUSE_MS));
  try {
    const res = await fetch(`https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/${jobId}`, {
      headers: { "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36" } });
    if (res.status === 429) { jdBlocked = true; return pageJd(jobId); }
    if (!res.ok) return "";
    const html = await res.text();
    const block = (html.match(/show-more-less-html__markup[^>]*>([\s\S]*?)<\/div>/) || [])[1] || "";
    return block.replace(/<(br|\/p|\/li|\/h\d)[^>]*>/gi, "\n").replace(/<[^>]+>/g, "")
      .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;|&apos;/g, "'").replace(/&quot;/g, '"')
      .replace(/\n{3,}/g, "\n\n").trim();
  } catch { return ""; }
}


function postedDate(text) {
  const m = text.match(/(\d+)\s+(minute|hour|day|week|month)s?\s+ago/i);
  const days = !m ? 0 : { minute: 0, hour: 0, day: 1, week: 7, month: 30 }[m[2].toLowerCase()] * Number(m[1]);
  return new Date(Date.now() - days * 864e5).toISOString().slice(0, 10);
}

const seen = [];
const totals = { searched: 0, cards: 0, aggregators: 0, created: 0, already: 0, errors: 0, jd: 0, backfilled: 0 };
for (const [i, query] of QUERIES.entries()) {
  if (i) await new Promise((r) => setTimeout(r, PAUSE_MS));
  await page.goto(`https://www.linkedin.com/jobs/search-results/?keywords=${encodeURIComponent(query)}&sortBy=DD`);
  const loaded = await page.waitForSelector(CARD, { timeout: 20000 }).then(() => true, () => false);
  if (!loaded) {
    const where = await page.evaluate(() => location.href);
    if (/login|authwall|checkpoint/.test(where)) throw new Error(`LinkedIn wants a sign in or check: ${where}`);
    console.log(`no results for: ${query}`);
    continue;
  }
  totals.searched += 1;
  const cards = await page.evaluate((sel) => [...document.querySelectorAll(sel)].map((c) => ({
    id: c.getAttribute("componentkey").replace(/\D+/g, ""),
    lines: c.innerText.split("\n").map((s) => s.trim()).filter(Boolean),
  })), CARD);
  for (const { id, lines: raw } of cards) {
    // Layout: "<title>", "<company>", "<location>", then extras. A verified posting adds a
    // "<title> (Verified job)" line, and some cards repeat the plain title; both pushed the
    // title into the company slot (2026-12-30: Remote Hunter reposts saved as company
    // "Software Engineer I"). Drop every repeat of the title before reading the slots.
    const role = (raw[0] || "").replace(/\s*\(Verified job\)$/, "");
    const lines = [role, ...raw.slice(1).filter((l) => l.replace(/\s*\(Verified job\)$/, "") !== role)];
    const company = lines[1] || "";
    const location = lines[2] || "";
    if (!id || !role || !company) continue;
    totals.cards += 1;
    seen.push({ url: `https://www.linkedin.com/jobs/view/${id}`, company, role, location, raw });
    // A company slot holding a number or a date is a card layout this parser does not know.
    if (/^[\d\s,./-]+$/.test(company)) { totals.unreadable = (totals.unreadable || 0) + 1; continue; }
    if (AGGREGATOR.test(lines.slice(1, 4).join(" "))) { totals.aggregators += 1; continue; }
    const url = `https://www.linkedin.com/jobs/view/${id}`;
    const jd_text = knownUrls.has(url) ? "" : await fetchJd(id);
    if (jd_text.length >= JD_MIN_CHARS) totals.jd += 1;
    knownUrls.add(url);
    const body = {
      company, role, location, url, jd_text,
      source: "LinkedIn (browser sweep)",
      posted: postedDate(lines.join(" ")),
      notes: "staged by linkedin_browser_sweep",
    };
    try {
      const { ok, body: out } = await api("/api/research", { method: "POST", body: JSON.stringify(body) });
      if (!ok) { totals.errors += 1; continue; }
      out.created ? (totals.created += 1) : (totals.already += 1);
      if (out.created) console.log(`  new: ${company} | ${role} | ${location}`);
    } catch {
      totals.errors += 1;
    }
  }
}
// Backfill: LinkedIn dossiers waiting for research with no description (staged before this
// step existed, or whose fetch hit a 429), so their research run has something to read.
const jobs = await api("/api/jobs");
const waiting = (Array.isArray(jobs.body) ? jobs.body : []).filter((j) =>
  ["discovered", "researching"].includes(j.status) && /linkedin\.com\/jobs\/view\/\d+/.test(j.job_url || ""));
for (const j of waiting.slice(0, BACKFILL_LIMIT * 2)) {
  if (totals.backfilled >= BACKFILL_LIMIT) break;
  const full = await api(`/api/jobs/${j.id}`);
  if ((full.body.jd_text || "").trim().length >= JD_MIN_CHARS) continue;
  const text = await fetchJd(j.job_url.match(/\/jobs\/view\/(\d+)/)[1]);
  if (text.length < JD_MIN_CHARS) continue;
  const patched = await api(`/api/jobs/${j.id}?session=linkedin%20sweep`, { method: "PATCH", body: JSON.stringify({ jd_text: text }) });
  if (patched.ok) { totals.backfilled += 1; console.log(`  description added: ${j.company}`); }
}
if (jdBlocked) console.log("public descriptions answered 429; read the rest from the signed-in job pages");

// Every card read, for checking a run (and for repairing rows if the card layout changes).
const logDir = `${os.homedir()}/job-machine/logs`;
await fs.mkdir(logDir, { recursive: true });
await fs.writeFile(`${logDir}/linkedin-sweep-last.json`, JSON.stringify(seen, null, 1));
console.log(`sweep done: ${JSON.stringify(totals)}`);
