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

// The US first and widest, then a couple of searches each elsewhere (tier A2 and anywhere).
const US = ["entry level software engineer", "junior full stack developer", "backend engineer",
  "AI engineer", "new grad software engineer"];
const ELSEWHERE = ["junior software engineer", "AI engineer"];
const QUERIES = [
  ...US.map((q) => `${q} remote jobs in United States posted in the past week`),
  ...["United Kingdom", "Australia"].flatMap((place) =>
    ELSEWHERE.map((q) => `${q} remote jobs in ${place} posted in the past week`)),
  ...ELSEWHERE.map((q) => `${q} remote jobs anywhere in the world posted in the past week`),
];
const PAUSE_MS = 6000;
// Staffing firms and job aggregators repost other companies' roles.
const AGGREGATOR = /remote hunter|taskverse|talentally|sotalent|jobot|dice\b|crossover|hire ?with|recruit|staffing|talent (?:group|partners|solutions)|jobs? ?(?:board|list)|torentify|jobgether|talenthop|joinrs|ampcus|raas infotek|pro integrate/i;
const CARD = "div[role=button][componentkey^='job-card-component-ref-']";

const env = await fs.readFile(`${os.homedir()}/.jm-remote`, "utf8");
const read = (key) => (env.match(new RegExp(`^export ${key}=(.*)$`, "m")) || [])[1]?.trim();
const API = read("JOB_MACHINE_API");
const TOKEN = read("JOB_MACHINE_API_TOKEN");
if (!API || !TOKEN) throw new Error("~/.jm-remote must set JOB_MACHINE_API and JOB_MACHINE_API_TOKEN");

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

function postedDate(text) {
  const m = text.match(/(\d+)\s+(minute|hour|day|week|month)s?\s+ago/i);
  const days = !m ? 0 : { minute: 0, hour: 0, day: 1, week: 7, month: 30 }[m[2].toLowerCase()] * Number(m[1]);
  return new Date(Date.now() - days * 864e5).toISOString().slice(0, 10);
}

const seen = [];
const totals = { searched: 0, cards: 0, aggregators: 0, created: 0, already: 0, errors: 0 };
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
  for (const { id, lines } of cards) {
    // Layout: "<title>", "<company>", "<location>", then extras. A verified posting adds a
    // first line "<title> (Verified job)" before the plain title, shifting the rest by one.
    const start = /\(Verified job\)$/.test(lines[0] || "") ? 1 : 0;
    const role = (lines[start] || "").replace(/\s*\(Verified job\)$/, "");
    const company = lines[start + 1] || "";
    const location = lines[start + 2] || "";
    if (!id || !role || !company) continue;
    totals.cards += 1;
    seen.push({ url: `https://www.linkedin.com/jobs/view/${id}`, company, role, location });
    if (AGGREGATOR.test(company)) { totals.aggregators += 1; continue; }
    const body = {
      company, role, location,
      url: `https://www.linkedin.com/jobs/view/${id}`,
      source: "LinkedIn (browser sweep)",
      posted: postedDate(lines.join(" ")),
      notes: "staged by linkedin_browser_sweep",
    };
    try {
      const res = await fetch(`${API}/api/research`, {
        method: "POST",
        headers: { Authorization: `Bearer ${TOKEN}`, "X-Job-Machine": "dashboard", "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const out = await res.json();
      if (!res.ok) { totals.errors += 1; continue; }
      out.created ? (totals.created += 1) : (totals.already += 1);
      if (out.created) console.log(`  new: ${company} | ${role} | ${location}`);
    } catch {
      totals.errors += 1;
    }
  }
}
// Every card read, for checking a run (and for repairing rows if the card layout changes).
const logDir = `${os.homedir()}/job-machine/logs`;
await fs.mkdir(logDir, { recursive: true });
await fs.writeFile(`${logDir}/linkedin-sweep-last.json`, JSON.stringify(seen, null, 1));
console.log(`sweep done: ${JSON.stringify(totals)}`);
