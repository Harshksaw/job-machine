// Quick fill engine shared by every ATS script. Python prepends `const PAYLOAD = {...};`
// and appends one ATS file that calls runQuickFill(config). Runs under `ego-browser nodejs`.
//
// NEVER SUBMITS. Every click goes through safeClick, which refuses any control whose text
// or value reads like submit, apply, send, finish or continue. No Enter key presses and no
// form.submit()/requestSubmit() anywhere: Enter in a text input can submit a form.
// Free text questions are left empty and reported. Results carry labels, never values.

const SUBMIT_WORDS = /\b(submit|apply|send|finish|continue|next|review|done)\b/i;
const DEMOGRAPHIC = /\b(gender|race|racial|ethnic|ethnicity|veteran|disabilit|hispanic|latin|sexual orientation|pronoun|transgender|age\b|your current age|communities|lgbt)/i;

const HALLUCINATION_RE = /\bsawhney\b|\bexample\.com\b|latin america\s*\(remote\)|\b6\+\s*years\b/i;
const DECLARATION_RE = /non.?compet|restriction|employment agreement|relative|family member|worked (for|at)|personally know|criminal|convict|conflict of interest|currently employed|background check|security clearance/i;
const STOP_WORDS = new Set(["a", "an", "the", "and", "or", "of", "to", "in", "for", "your", "you", "are", "is", "be", "do", "with", "on", "at", "this", "what"]);

function normLabel(s) {
  return (s || "").toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/\s+/g, " ").trim();
}

function tokenSimilarity(a, b) {
  const na = normLabel(a);
  const nb = normLabel(b);
  if (!na || !nb) return 0;
  if (na === nb) return 1;
  const wa = new Set(na.split(" ").filter((w) => w && !STOP_WORDS.has(w)));
  const wb = new Set(nb.split(" ").filter((w) => w && !STOP_WORDS.has(w)));
  if (!wa.size || !wb.size) return 0;
  let shared = 0;
  for (const w of wa) if (wb.has(w)) shared++;
  return shared / new Set([...wa, ...wb]).size;
}

function matchSavedAnswer(label, answers) {
  if (!Array.isArray(answers) || !answers.length) return null;
  let best = null;
  let bestScore = 0;
  for (const item of answers) {
    if (!item || !item.question || !item.answer) continue;
    const score = tokenSimilarity(label, item.question);
    if (score > bestScore) {
      bestScore = score;
      best = item;
    }
  }
  return bestScore >= 0.72 ? best : null;
}

function pickOptionText(options, patterns) {
  const texts = (options || []).map((o) => (typeof o === "string" ? o : o.text || ""));
  for (const pat of patterns) {
    const hit = texts.find((t) => pat.test(t));
    if (hit) return hit;
  }
  return "";
}

function matchStanding(label, kind, options, standing, required) {
  if (!standing || typeof standing !== "object") return null;
  const l = (label || "").toLowerCase().replace(/\s+/g, " ").trim();
  if (/sponsor|require\b.{0,40}\b(work )?(authori[sz]ation|permit)\b/.test(l)) {
    if (/(authori[sz]ed|eligible|legally|right to work|permitted to work)/.test(l)) {
      const place = /canada/.test(l) ? standing.authorized_canada : /united states|\bu\.?s\.?\b|america/.test(l) ? standing.authorized_us : "";
      if (place) return { field: "standing", value: place };
    }
    if (standing.sponsorship) return { field: "standing", value: standing.sponsorship };
  }
  if (/(authori[sz]ed|eligible|legally|right to work|permitted to work)/.test(l)) {
    if (/united states|\bu\.?s\.?a?\b|america/.test(l) && standing.authorized_us) {
      return { field: "standing", value: pickOptionText(options, [/^yes\b/i]) || standing.authorized_us };
    }
    if (/canada|canadian/.test(l) && standing.authorized_canada) {
      return { field: "standing", value: pickOptionText(options, [/^yes\b/i]) || standing.authorized_canada };
    }
  }
  if (/\b(how|where) did you (hear|find|learn|discover)\b|\bhear(d)? about (us|this|the|our)\b/.test(l)) {
    if (!required && /\boptional\b/.test(l)) return { skip: "optional: left blank by standing rule" };
    if (options && options.length) {
      const chosen = pickOptionText(options, [/career/i, /company (web)?site|corporate|official/i, /linkedin/i, /^other/i]);
      return chosen ? { field: "standing", value: chosen } : null;
    }
    if (standing.hear) return { field: "standing", value: standing.hear };
  }
  if (/\b(i )?(agree|consent|acknowledge)\b|\bprivacy (policy|notice)\b/.test(l) && !DECLARATION_RE.test(l)) {
    if (!required) return { skip: "optional consent: left unticked by standing rule" };
    if (kind === "checkbox") return { field: "standing", value: "Yes", check: true };
    const chosen = pickOptionText(options, [/^(yes|i agree|agree|i consent)/i]);
    return { field: "standing", value: chosen || standing.consent || "Yes" };
  }
  if (/\bsalary|\bcompensation\b|pay expectation|expected pay|desired pay/.test(l) && !/hourly|per hour|\/\s*hr|an hour/.test(l)) {
    const val = (kind === "number" || /\b(digits?|numeric|number)\b/.test(l)) ? standing.salary_numeric : standing.salary;
    if (val) return { field: "standing", value: val };
  }
  if (/start date|earliest start|date available|when can you start|available to start|how soon|desired start/.test(l) && !/notice period|time ?zone|overlap|interview|hours|schedule/.test(l)) {
    if (/how soon|weeks/.test(l) && !/date/.test(l) && standing.start_weeks) return { field: "standing", value: standing.start_weeks };
    const val = kind === "date" ? standing.start_date_iso : standing.start_date;
    if (val) return { field: "standing", value: val };
  }
  return null;
}

// Self ID questions answered from Harsh's local standing rules (payload.standing.demographics).
// Only gender, Hispanic or Latino, race, veteran and disability; anything else stays blank.
const DEMO_KEYS = [
  ["hispanic", /hispanic|latin[oax]/, { No: [/^no\b/i, /not hispanic/i] }],
  ["veteran", /veteran/, { any: [/not a (protected )?veteran/i, /^i am not/i, /^no\b/i] }],
  ["disability", /disabilit/, { any: [/prefer not|do not wish|don.?t wish|decline|choose not/i] }],
  ["gender", /\bgender\b|\bsex\b/, { Male: [/^male\b/i, /^man\b/i], Female: [/^female\b/i, /^woman\b/i] }],
  ["race", /\brace\b|racial|ethnic/, { Asian: [/^asian\b/i, /\basian\b/i] }],
];
function demographic(l, kind, options) {
  const demo = PAYLOAD.standing?.demographics || {};
  if (/orientation|transgender|pronoun|\bage\b|communit|lgbt/.test(l)) return { skip: "voluntary self ID, left blank" };
  for (const [key, re, pats] of DEMO_KEYS) {
    if (!re.test(l) || !demo[key]) continue;
    if (!(kind === "boolean" || kind === "radio" || kind === "select")) return { skip: "voluntary self ID, left blank" };
    const want = pats[demo[key]] || pats.any || [new RegExp("^" + demo[key].replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i")];
    const chosen = (options || []).length ? pickOptionText(options, want) : demo[key];
    if (chosen) return { field: "standing", value: chosen };
  }
  return { skip: "voluntary self ID, left blank" };
}

// label + control kind -> { field, value, search? } | { skip: reason } | null (unknown)
function classify(label, kind, fields, options, required) {
  const l = (label || "").toLowerCase().replace(/\s+/g, " ").trim();
  if (!l) return null;
  if (DEMOGRAPHIC.test(l)) return demographic(l, kind, options);
  const pick = (field, extra = {}) => ({ field, value: fields[field] || "", ...extra });
  const choice = kind === "boolean" || kind === "radio" || kind === "select";

  // Sponsorship first: "require sponsorship to legally work in Canada" also reads as an
  // authorization question, and answering it with the authorization Yes is wrong.
  if (/sponsor|visa/.test(l)) {
    return { field: "sponsorship", value: fields.sponsorship || PAYLOAD.standing?.sponsorship || "" };
  }
  if (/(authori[sz]ed|eligible|legally|right to work|permit(ted)? to work)/.test(l)) {
    if (/canada|canadian/.test(l) && !/united states|\bu\.?s\.?\b|america/.test(l)) {
      return { field: "authorized_canada", value: fields.authorized_canada || PAYLOAD.standing?.authorized_canada || "" };
    }
    const st = matchStanding(label, kind, options, PAYLOAD.standing, required);
    if (st) return st;
    return { skip: "work authorization for a country other than Canada or US" };
  }
  if (kind === "select" && /country/.test(l)) return pick("country");
  if (kind === "textarea" && /cover letter/i.test(l) && PAYLOAD.cover_letter) {
    return { field: "cover_letter", value: PAYLOAD.cover_letter };
  }
  if (choice || kind === "checkbox" || kind === "date" || kind === "number") {
    const savedChoice = matchSavedAnswer(label, PAYLOAD.answers);
    if (savedChoice) return { field: "saved_answer", value: savedChoice.answer };
    const st = matchStanding(label, kind, options, PAYLOAD.standing, required);
    if (st) return st;
    return null;
  }
  if (kind === "textarea") {
    const savedArea = matchSavedAnswer(label, PAYLOAD.answers);
    if (savedArea) return { field: "saved_answer", value: savedArea.answer };
    return null;
  }

  if (/pronunc|company|employer|school|university|college|referr|reference|manager|emergency/.test(l)) return null;
  if (/first name|given name/.test(l)) return pick(/preferred/.test(l) ? "preferred_name" : "first_name");
  if (/last name|surname|family name/.test(l)) return pick("last_name");
  if (/preferred name|nickname/.test(l)) return pick("preferred_name");
  if (/^(full |legal |your )?name\b/.test(l) || /full name|legal name/.test(l)) return pick("full_name");
  if (/e-?mail/.test(l)) return pick("email");
  if (/phone|mobile|cell/.test(l)) return pick("phone");
  if (/linkedin/.test(l)) return pick("linkedin");
  if (/website|portfolio|personal site|blog/.test(l)) return pick("website");
  if (/github/.test(l)) return pick("github");
  if (/country/.test(l)) return pick("country", { search: fields.country || "" });
  if (/\b(city|location|where are you (based|located)|based in|reside|current address)\b/.test(l)) {
    const city = (fields.location || "").split(",")[0].trim();
    return pick("location", { search: city });
  }
  const savedText = matchSavedAnswer(label, PAYLOAD.answers);
  if (savedText) return { field: "saved_answer", value: savedText.answer };
  return matchStanding(label, kind, options, PAYLOAD.standing, required);
}

function newResult() {
  return {
    quick_fill: 1, ats: PAYLOAD.ats, spaceId: null, url: PAYLOAD.url,
    filled: [], blanks: [], questions: [], errors: [], notes: [], captcha: false,
    finish: PAYLOAD.finish, elapsed_ms: 0,
  };
}

// Refuses anything that could send the application. `css` is a CSS selector.
async function safeClick(page, css, label) {
  const info = await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const own = el.closest("label") || el;
    return {
      text: [el.innerText, el.value, el.getAttribute("aria-label"), own.innerText]
        .filter(Boolean).join(" ").slice(0, 200),
      type: (el.getAttribute("type") || "").toLowerCase(),
      tag: el.tagName,
    };
  }, css);
  if (!info) throw new Error(`nothing to click for ${label}`);
  if (SUBMIT_WORDS.test(info.text)) throw new Error(`refused to click "${info.text.slice(0, 40)}"`);
  if (info.tag === "BUTTON" && info.type === "submit" && !/^\s*(yes|no)\s*$/i.test(info.text)) {
    throw new Error("refused to click a submit type button");
  }
  return page.click(css, { label: label.slice(0, 40) });
}

// The one click allowed on a control that reads "Apply": a page level opener such as
// Wellfound's "Apply" button that only opens the apply panel. It must be a BUTTON with an
// explicit type="button", outside every form and dialog, enabled, with no form attribute,
// and its whole text must be "Apply" or "Apply now". Anything else is refused, so the
// final send control inside the panel can never be reached through here; that one stays
// behind safeClick, which refuses it.
const OPENER_TEXT = /^\s*apply( now)?\s*$/i;
async function clickApplyOpener(page, css) {
  const info = await page.evaluate(({ sel, words }) => {
    const opener = new RegExp(words, "i");
    const shown = [...document.querySelectorAll(sel)].filter((el) => el.offsetParent !== null || el.getClientRects().length);
    if (!shown.length) return { refuse: "no apply opener on the page" };
    const el = shown[0];
    const text = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    if (el.tagName !== "BUTTON") return { refuse: `opener is a ${el.tagName}, not a button` };
    if ((el.getAttribute("type") || "").toLowerCase() !== "button") return { refuse: "opener is not type=button" };
    if (el.closest("form") || el.hasAttribute("form")) return { refuse: "opener belongs to a form" };
    if (el.closest('[role="dialog"], dialog, [aria-modal="true"]')) return { refuse: "opener is inside a dialog" };
    if (el.disabled || el.getAttribute("aria-disabled") === "true") return { refuse: "opener is disabled" };
    if (!opener.test(text)) return { refuse: `opener text "${text.slice(0, 40)}" is not Apply` };
    document.querySelectorAll("[data-qf-opener]").forEach((o) => o.removeAttribute("data-qf-opener"));
    el.setAttribute("data-qf-opener", "1");
    return { text };
  }, { sel: css, words: OPENER_TEXT.source });
  if (info.refuse) throw new Error(`refused apply opener: ${info.refuse}`);
  return page.click('[data-qf-opener="1"]', { label: "open apply panel" });
}

async function setText(page, css, value) {
  try {
    await page.fill(css, value, { clearFirst: true, timeout: 4000 });
  } catch {
    // Off viewport or a docked sidebar: click it, select its text, then type over it.
    await safeClick(page, css, "focus field");
    await page.evaluate((sel) => document.querySelector(sel)?.select?.(), css);
    await page.keyboard.insertText(value);
  }
  return page.evaluate((sel) => document.querySelector(sel)?.value || "", css);
}

// Type into an autocomplete and click the option that best matches.
// A react-select (Greenhouse) input is a few pixels wide under its placeholder div, so a
// click on it times out: open the control instead, then type into the focused input.
async function setCombobox(page, css, search, want) {
  const control = await page.evaluate((sel) => {
    const c = document.querySelector(sel)?.closest(".select__control");
    document.querySelectorAll("[data-qf-control]").forEach((o) => o.removeAttribute("data-qf-control"));
    if (!c) return false;
    c.setAttribute("data-qf-control", "1");
    return true;
  }, css);
  if (control) {
    await safeClick(page, '[data-qf-control="1"]', "open select");
    await page.keyboard.insertText(search);
  } else {
    await setText(page, css, search);
  }
  const deadline = Date.now() + 6000;
  let chosen = null;
  while (Date.now() < deadline && !chosen) {
    chosen = await page.evaluate(({ sel, want, search }) => {
      const input = document.querySelector(sel);
      const owns = input?.getAttribute("aria-controls") || input?.getAttribute("aria-owns");
      const root = input?.closest(".select-shell") || (owns && document.getElementById(owns)) || document;
      const opts = [...root.querySelectorAll('[role="option"], .select__option, .dropdown-location, [class*="option" i][id*="option" i]')]
        .filter((o) => o.offsetParent !== null && (o.innerText || "").trim());
      if (!opts.length) return null;
      const norm = (s) => s.toLowerCase();
      const parts = norm(want).split(",").map((s) => s.trim()).filter(Boolean);
      const score = (o) => parts.filter((p) => norm(o.innerText).includes(p)).length;
      const best = opts.filter((o) => norm(o.innerText).includes(norm(search)))
        .sort((a, b) => score(b) - score(a))[0];
      if (!best) return { none: true };
      document.querySelectorAll("[data-qf-option]").forEach((o) => o.removeAttribute("data-qf-option"));
      best.setAttribute("data-qf-option", "1");
      return { text: best.innerText.trim().slice(0, 80) };
    }, { sel: css, want, search });
    if (!chosen) await page.waitForTimeout(300);
  }
  if (!chosen || chosen.none) return false;
  await safeClick(page, '[data-qf-option="1"]', "pick option");
  return true;
}

// Tag every fillable control with data-qf and describe it. Runs in the page.
function discoverInPage(cfg) {
  const visible = (el) => !!(el.offsetParent || el.getClientRects().length);
  const text = (el) => (el ? (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim() : "");
  const containerOf = (el) => el.closest(cfg.entry) || el.closest("fieldset") || el.parentElement;
  const labelOf = (el) => {
    const byFor = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    const lab = el.labels?.[0] || byFor;
    const aria = el.getAttribute("aria-labelledby");
    const ariaText = aria && aria.split(/\s+/).map((id) => text(document.getElementById(id))).join(" ");
    const box = containerOf(el);
    const title = box && box.querySelector(cfg.title);
    return (text(title) || text(lab) || ariaText || el.getAttribute("aria-label") || el.placeholder || "")
      .replace(/[*✱]\s*$/, "").trim();
  };
  const requiredOf = (el) => {
    const box = containerOf(el);
    const title = box && box.querySelector(cfg.title);
    return !!(el.required || el.getAttribute("aria-required") === "true" ||
      /required/i.test(title?.className || "") || /[*✱]\s*$/.test(text(title) || text(el.labels?.[0])));
  };
  const out = [];
  let n = 0;
  const tag = (el) => { el.setAttribute("data-qf", String(++n)); return `[data-qf="${n}"]`; };
  const seenGroups = new Set();
  // cfg.scope: the panel that holds the form (Wellfound's dialog); the page otherwise.
  const panels = cfg.scope ? [...document.querySelectorAll(cfg.scope)].filter(visible) : [];
  const root = panels.length ? panels[panels.length - 1] : document;
  for (const el of root.querySelectorAll("input, textarea, select")) {
    const type = (el.getAttribute("type") || el.tagName).toLowerCase();
    if (el.closest(cfg.skip || "[data-qf-never]")) continue;
    if (type === "file") {
      const label = labelOf(el) || text(containerOf(el));
      out.push({ css: tag(el), id: el.id, kind: "file", label, required: requiredOf(el) });
      continue;
    }
    if (["hidden", "submit", "button", "image", "reset", "search"].includes(type)) continue;
    if (type === "radio" || type === "checkbox") {
      const box = el.closest("fieldset") || containerOf(el);
      if (!box || seenGroups.has(box)) continue;
      // Ashby yes/no: two buttons with data-option over a hidden checkbox.
      const yes = box.querySelector('button[data-option="yes"]');
      const no = box.querySelector('button[data-option="no"]');
      seenGroups.add(box);
      const title = box.querySelector(cfg.title) || box.querySelector("legend, label");
      const label = text(title).replace(/[*✱]\s*$/, "").trim();
      const required = /required/i.test(title?.className || "") || /[*✱]\s*$/.test(text(title)) || el.required;
      if (yes && no) {
        out.push({ kind: "boolean", label, required, yes: tag(yes), no: tag(no) });
        continue;
      }
      const inputs = [...box.querySelectorAll(`input[type="${type}"]`)];
      if (inputs.length === 1 && type === "checkbox") {
        out.push({ css: tag(inputs[0]), kind: "checkbox", label: labelOf(el) || label, required });
        continue;
      }
      out.push({
        kind: type === "radio" ? "radio" : "checkbox", label, required,
        options: inputs.map((i) => ({ css: tag(i), text: text(i.labels?.[0]) || i.value })),
      });
      continue;
    }
    // react-select's hidden required input repeats the label of the real combobox.
    if (el.getAttribute("aria-hidden") === "true") continue;
    if (!visible(el) && el.tagName !== "SELECT") continue;
    const combo = el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list" ||
      /autocomplete|select__input/i.test(el.className || "");
    const kind = el.tagName === "TEXTAREA" ? "textarea" : el.tagName === "SELECT" ? "select" : combo ? "combobox" : type === "date" ? "date" : type === "number" ? "number" : "text";
    const item = { css: tag(el), kind, label: labelOf(el), required: requiredOf(el) };
    if (kind === "select") item.options = [...el.options].map((o) => o.text.trim()).filter(Boolean);
    if (el.value && kind !== "select") item.prefilled = true;
    out.push(item);
  }
  const resumeArea = cfg.keepAttachedResume && [...root.querySelectorAll("*")].find((n) => n.children.length < 8 && /resume|\bcv\b/i.test(n.innerText || "") && /\.(pdf|docx?)\b/i.test(n.innerText || ""));
  return {
    controls: out,
    attachedResume: !!resumeArea,
    captcha: !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]'),
  };
}

async function fillResume(page, cfg, controls, result, attached) {
  const files = controls.filter((c) => c.kind === "file");
  if (cfg.keepAttachedResume && attached) {
    for (const f of files) result.blanks.push({ label: f.label || "file upload", reason: "a resume is already attached, left as is" });
    result.notes.push("resume: the resume already attached to the panel was kept");
    return;
  }
  if (cfg.keepAttachedResume && !files.length) {
    result.notes.push("resume: no upload field in the panel, the site sends the profile resume");
    return;
  }
  const target = (cfg.resume && files.find((f) => f.id === cfg.resume)) ||
    files.find((f) => /resume|cv\b/i.test(f.label) && !/cover/i.test(f.label));
  for (const f of files) if (f !== target) result.blanks.push({ label: f.label || "file upload", reason: "file field left for Harsh" });
  if (!target) return result.blanks.push({ label: "Resume", reason: "no resume upload found" });
  if (!PAYLOAD.resume) return result.blanks.push({ label: target.label || "Resume", reason: "resume.pdf missing" });
  await page.setInputFiles(target.css, [PAYLOAD.resume]);
  const name = PAYLOAD.resume.split("/").pop();
  const ok = await page.waitForFunction((n) => document.body.innerText.includes(n), name, { timeout: 15000 })
    .then(() => true, () => false);
  if (ok) result.filled.push({ label: target.label || "Resume", field: "resume" });
  else result.errors.push("resume upload not confirmed on the page");
}

function overBudget(started) {
  return Date.now() - started > (PAYLOAD.budget_ms || 70000);
}

async function fillControls(page, controls, result, started) {
  const fields = PAYLOAD.fields || {};
  const filledRefs = [];
  for (const c of controls) {
    if (c.kind === "file") continue;
    if (overBudget(started)) { result.errors.push("time budget reached, rest left blank"); break; }
    const label = c.label || "(unlabelled)";
    const hit = classify(c.label, c.kind, fields, c.options, !!c.required);
    try {
      if (hit && hit.skip) { result.blanks.push({ label, reason: hit.skip }); continue; }
      if (!hit) {
        if (c.kind === "text" || c.kind === "textarea") result.questions.push({ label, required: !!c.required });
        else result.blanks.push({ label, reason: `unmatched ${c.kind}`, required: !!c.required });
        continue;
      }
      if (!hit.value && !hit.check) { result.blanks.push({ label, reason: `no answer saved for ${hit.field}` }); continue; }
      let ok = false;
      if (c.kind === "boolean") {
        const yes = /^y/i.test(hit.value);
        await safeClick(page, yes ? c.yes : c.no, yes ? "answer yes" : "answer no");
        ok = await page.evaluate((s) => document.querySelector(s)?.getAttribute("aria-pressed") === "true", yes ? c.yes : c.no);
      } else if (c.kind === "checkbox" && hit.check && c.css) {
        await safeClick(page, c.css, "tick consent");
        ok = await page.evaluate((s) => !!document.querySelector(s)?.checked, c.css);
      } else if (c.kind === "radio") {
        const opt = c.options.find((o) => o.text.trim().toLowerCase() === hit.value.toLowerCase());
        if (opt) { await safeClick(page, opt.css, "choose option"); ok = true; }
      } else if (c.kind === "select") {
        const opt = c.options.find((o) => o.toLowerCase() === hit.value.toLowerCase());
        if (opt) { await page.selectOption(c.css, { label: opt }); ok = true; }
      } else if (c.kind === "combobox") {
        ok = await setCombobox(page, c.css, hit.search || hit.value, hit.value);
      } else if (c.kind === "text" || c.kind === "textarea" || c.kind === "date" || c.kind === "number") {
        ok = (await setText(page, c.css, String(hit.value))).trim() !== "";
      }
      if (ok) {
        result.filled.push({ label, field: hit.field });
        if (c.css) filledRefs.push({ css: c.css, label, kind: c.kind });
      } else {
        result.blanks.push({ label, reason: `could not set ${hit.field}`, required: !!c.required });
      }
    } catch (error) {
      result.blanks.push({ label, reason: `error: ${String(error.message || error).slice(0, 120)}` });
    }
  }
  return filledRefs;
}

async function verifyFilled(page, filledRefs, result) {
  if (!Array.isArray(filledRefs) || !filledRefs.length) {
    result.verified_count = 0;
    result.hallucination_flags = [];
    return;
  }
  const check = await page.evaluate(({ refs, patSource }) => {
    const pat = new RegExp(patSource, "i");
    let verified = 0;
    const flagged = [];
    for (const ref of refs) {
      const el = document.querySelector(ref.css);
      if (!el) continue;
      const val = ref.kind === "checkbox"
        ? (el.checked ? "Yes" : "")
        : ref.kind === "combobox"
          ? (el.closest(".select__control")?.querySelector(".select__single-value")?.innerText || el.value || "")
          : (el.value || "");
      if (String(val).trim()) verified++;
      if ((ref.kind === "text" || ref.kind === "textarea") && pat.test(String(val))) {
        flagged.push(ref.label);
      }
    }
    return { verified, flagged };
  }, { refs: filledRefs, patSource: HALLUCINATION_RE.source });
  result.verified_count = check.verified;
  result.hallucination_flags = check.flagged;
}

// cfg: { ready | readyAny: css that proves the page loaded, entry, title, skip, resume?,
//        scope?: css of the panel holding the form, keepAttachedResume?,
//        prepare?(page, task, result): runs before discovery, after?(page, task, result) }
async function runQuickFill(cfg) {
  const started = Date.now();
  const result = newResult();
  let task = null;
  try {
    task = await taskSpace(PAYLOAD.space_name);
    result.spaceId = task.spaceId;
    console.log(JSON.stringify({ quick_fill_space: task.spaceId }));
    const page = task.page("p1");
    await page.goto(PAYLOAD.url, { timeout: 30000 });
    // A selector that may match more than once (Wellfound's two Apply buttons) waits by function.
    if (cfg.readyAny) {
      await page.waitForFunction((sel) => !!document.querySelector(sel), cfg.readyAny, { timeout: 25000 });
    } else {
      await page.waitForSelector(`loc=css:${cfg.ready}`, { timeout: 25000 });
    }
    if (cfg.prepare) await cfg.prepare(page, task, result);
    result.url = await page.url();
    const found = await page.evaluate(discoverInPage, { entry: cfg.entry, title: cfg.title, skip: cfg.skip, scope: cfg.scope,
      keepAttachedResume: !!cfg.keepAttachedResume });
    result.captcha = found.captcha;
    // Resume first: on Ashby an upload after typing can fail and parse over typed values.
    await fillResume(page, cfg, found.controls, result, found.attachedResume);
    const filledRefs = await fillControls(page, found.controls, result, started);
    if (cfg.after) await cfg.after(page, task, result);
    await verifyFilled(page, filledRefs, result);
    if (PAYLOAD.screenshot) await page.screenshot({ path: PAYLOAD.screenshot }).catch(() => {});
  } catch (error) {
    result.errors.push(String(error.message || error).slice(0, 300));
  }
  result.elapsed_ms = Date.now() - started;
  if (task) {
    try {
      if (PAYLOAD.finish === "close") await task.finish({ keep: [] });
      else if (PAYLOAD.finish === "handoff") await task.handOff();
    } catch (error) {
      result.errors.push(`finish: ${String(error.message || error).slice(0, 120)}`);
    }
  }
  console.log(JSON.stringify(result));
}
