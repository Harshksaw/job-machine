// Wellfound quick fill (wellfound.com/jobs/<id>-<slug>). Harsh is signed in to Wellfound in
// Ego Lite. The form is a panel opened by the job page's "Apply" button. That button is
// pressed only through clickApplyOpener (type=button, outside any form or dialog, text
// exactly "Apply" or "Apply now"); the panel's own send button stays behind safeClick,
// which refuses it. The note to the company and every free text question stay empty and
// are reported by label. Any sign the application went out, a confirm prompt, or a popup
// stops the run before anything is filled.
const WF_OPENER = 'button[class*="applyButton"]';
const WF_PANEL = '[data-qf-panel="1"]';
const WF_SENT = "application (was )?(sent|submitted)|you('ve| have)? applied|already applied|applied on ";

// Runs in the page: the opener texts, whether the page says it was sent, and the panel.
function wellfoundState({ opener, sent, tag }) {
  const shown = (el) => !!(el && (el.offsetParent !== null || el.getClientRects().length));
  const text = (el) => (el ? (el.innerText || "").replace(/\s+/g, " ").trim() : "");
  const sentRe = new RegExp(sent, "i");
  const openers = [...document.querySelectorAll(opener)].filter(shown).map(text);
  const dialogs = [...document.querySelectorAll('[role="dialog"], [aria-modal="true"], .ReactModal__Content, dialog[open]')]
    .filter(shown);
  const forms = [...document.querySelectorAll("form")].filter((f) => shown(f) && f.querySelector("textarea, input:not([type=hidden]), select"));
  const panel = dialogs.find((d) => d.querySelector("textarea, input:not([type=hidden]), select")) || dialogs[0] ||
    forms.find((f) => f.querySelector("textarea")) || null;
  if (tag) {
    document.querySelectorAll("[data-qf-panel]").forEach((p) => p.removeAttribute("data-qf-panel"));
    if (panel) panel.setAttribute("data-qf-panel", "1");
  }
  const panelText = text(panel);
  const main = text(document.querySelector("main") || document.body).slice(0, 20000);
  return {
    openers,
    pageSent: sentRe.test(main),
    panel: !!panel,
    panelSent: sentRe.test(panelText),
    confirm: /are you sure|please confirm|confirm your/i.test(panelText),
    controls: panel ? panel.querySelectorAll("textarea, input:not([type=hidden]), select").length : 0,
    buttons: panel ? [...panel.querySelectorAll("button, [role=button], input[type=submit]")]
      .map((b) => text(b) || b.value || b.getAttribute("aria-label") || "").filter(Boolean).slice(0, 12) : [],
  };
}

function wfArgs(tag) {
  return { opener: WF_OPENER, sent: WF_SENT, tag };
}

await runQuickFill({
  readyAny: WF_OPENER,
  scope: WF_PANEL,
  entry: "fieldset, div:has(> label), div:has(> legend)",
  title: "label, legend",
  skip: "[data-qf-never]",
  resume: "",
  keepAttachedResume: true,
  async prepare(page, task, result) {
    const before = await page.evaluate(wellfoundState, wfArgs(false));
    if (before.openers.some((t) => /applied/i.test(t))) throw new Error("stopped: Wellfound shows this job as applied");
    if (before.pageSent) throw new Error("stopped: the page already reads as applied");
    if (!before.openers.length) throw new Error("stopped: no Apply button on the job page");
    const receipt = await clickApplyOpener(page, WF_OPENER);
    if (receipt && receipt.popups && receipt.popups.length) {
      for (const popup of receipt.popups) await task.page(popup.label).close().catch(() => {});
      throw new Error("stopped: Apply opened another page (external apply), nothing filled");
    }
    if (receipt && receipt.dialog) throw new Error("stopped: Apply raised a browser dialog, left for Harsh");
    const opened = await page.waitForFunction((args) => {
      const dialogs = [...document.querySelectorAll('[role="dialog"], [aria-modal="true"], .ReactModal__Content, dialog[open]')];
      const forms = [...document.querySelectorAll("form")].filter((f) => f.querySelector("textarea"));
      return [...dialogs, ...forms].some((d) => d.getClientRects().length && d.querySelector("textarea, input:not([type=hidden]), select")) ||
        new RegExp(args.sent, "i").test((document.querySelector("main") || document.body).innerText || "");
    }, wfArgs(false), { timeout: 12000 }).then(() => true, () => false);
    const after = await page.evaluate(wellfoundState, wfArgs(true));
    result.panel = { buttons: after.buttons, controls: after.controls };
    if (after.pageSent || after.panelSent) throw new Error("STOPPED: after opening, the page reads as sent; check Wellfound applications");
    if (!opened || !after.panel) throw new Error("stopped: the apply panel did not open");
    if (after.confirm) throw new Error("stopped: Wellfound asks to confirm something, left for Harsh");
  },
  async after(page, task, result) {
    const state = await page.evaluate(wellfoundState, wfArgs(false));
    if (state.pageSent || state.panelSent) {
      result.errors.push("the page reads as sent after filling; check Wellfound applications");
    } else if (state.panel) {
      result.sent_check = "not sent: panel still open, send button untouched";
    } else {
      result.errors.push("the apply panel closed during the fill; check Wellfound applications");
    }
  },
});
