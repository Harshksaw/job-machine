"""Learn from Harsh's own edits on a quick fill form.

Quick fill hands its TaskSpace to Harsh. While he holds it the agent may not touch it, so
this module only looks at a space after he hands control back (ownership is no longer
`agentDelegatedToUser`). It then reads the form without clicking anything, hands the space
straight back, and stores the values he typed in `data/learned_answers.json` (gitignored:
values never go into the public repo or a dossier activity). Nothing reaches
docs/PERSONAL-ANSWERS.md until Harsh approves it with `approve()`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import job_store
from app.fillers import ANSWERS_PATH, HANDOFF_TITLE, _SETTLED
from app.models import JobActivityInput

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "learned_answers.json"
LEARNED_TITLE = "Learned from your form edits"
SUBMITTED_TITLE = "Form page reads as submitted"
TIMEOUT_S = 60
# Handoffs older than this are not read again.
MAX_AGE = timedelta(days=3)
_SPACE = re.compile(r"Ego Lite spaceId:\s*(\d+)")
_FILLED = re.compile(r"^Filled:\s*(.*)$", re.M)
_LOCK = threading.Lock()

# Reads labels and values only. No click, no key press, no navigation.
READ_JS = r"""
const e = (await listTaskSpaces()).find((s) => s.id === PAYLOAD.space);
let out = { learn: 1, state: "gone" };
if (e && e.ownership === "agentDelegatedToUser") out = { learn: 1, state: "with_harsh" };
else if (e) {
  const t = e.ownership === "user" ? await claimTaskSpace(PAYLOAD.space) : await taskSpace(PAYLOAD.space);
  const p = (await t.pages())[0] ?? (await t.adopt((await t.tabs())[0].page));
  const values = await p.evaluate(() => {
    const text = (el) => (el ? (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim() : "");
    const clean = (s) => (s || "").replace(/[*✱]\s*$/, "").trim();
    const out = {};
    for (const c of document.querySelectorAll(".select__container")) {
      const v = [...c.querySelectorAll(".select__single-value, .select__multi-value__label")].map(text).join(" | ");
      out[clean(text(c.querySelector("label")))] = v;
    }
    for (const el of document.querySelectorAll("input, textarea, select")) {
      const type = (el.getAttribute("type") || el.tagName).toLowerCase();
      if (["hidden", "submit", "button", "file", "image", "reset"].includes(type)) continue;
      if (el.closest(".select__container") || el.getAttribute("aria-hidden") === "true" || /recaptcha/i.test(el.id || el.name || "")) continue;
      if (type === "radio" || type === "checkbox") {
        const box = el.closest("fieldset") || el.parentElement?.parentElement;
        const label = clean(text(box?.querySelector("legend, label")));
        if (!label || label in out) continue;
        out[label] = [...box.querySelectorAll("input:checked")].map((i) => text(i.labels?.[0]) || i.value).join(", ");
        continue;
      }
      const label = clean(text(el.labels?.[0]) || el.getAttribute("aria-label") || el.placeholder || el.name);
      if (!label) continue;
      out[label] = el.tagName === "SELECT" ? text(el.selectedOptions?.[0]) : el.value;
    }
    return { values: out, submitted: /thank you for applying|application (has been )?(submitted|received)/i.test(document.body.innerText) };
  });
  out = { learn: 1, state: "read", ownership: e.ownership, url: await p.url(), ...values };
  await t.handOff();
}
console.log(JSON.stringify(out));
"""


def _load() -> dict:
    try:
        return json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def read_space(space: int, *, runner=subprocess.run) -> dict:
    script = f"const PAYLOAD = {json.dumps({'space': space})};\n{READ_JS}"
    try:
        proc = runner(["ego-browser", "nodejs"], input=script, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"state": "error", "error": str(error)[:200]}
    for line in reversed(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if data.get("learn") == 1:
                return data
    return {"state": "error", "error": (proc.stderr or "no result line")[:200]}


def _filled_labels(detail: str) -> set[str]:
    match = _FILLED.search(detail or "")
    if not match or match.group(1).strip() == "none":
        return set()
    return {re.sub(r"\s*\([a-z_]+\)$", "", part).strip() for part in match.group(1).split("; ")}


def pending_handoffs(now: datetime | None = None) -> list[tuple[str, int, str]]:
    """(job_id, spaceId, handoff detail) for each unsettled dossier whose newest quick fill
    handoff is recent and has not been learned from yet."""
    now = now or datetime.now(timezone.utc)
    out = []
    for summary in job_store.list_summaries():
        if summary.status in _SETTLED:
            continue
        job = job_store.get_job(summary.id)
        if job is None:
            continue
        handoff = next((a for a in reversed(job.activities) if a.title == HANDOFF_TITLE), None)
        if handoff is None:
            continue
        created = datetime.fromisoformat(str(handoff.created_at).replace("Z", "+00:00"))
        if now - created > MAX_AGE:
            continue
        space = _SPACE.search(handoff.detail or "")
        if not space or space.group(1) == "None":
            continue
        learned = any(a.title == LEARNED_TITLE and a.external_id == f"learn/{space.group(1)}"
                      for a in job.activities)
        if not learned:
            out.append((job.id, int(space.group(1)), handoff.detail or ""))
    return out


def learn_from_handoffs(*, runner=subprocess.run, now: datetime | None = None) -> list[dict]:
    """One pass over pending handoffs. Spaces Harsh still holds are left alone."""
    if not _LOCK.acquire(blocking=False):
        return []
    try:
        report = []
        for job_id, space, detail in pending_handoffs(now):
            read = read_space(space, runner=runner)
            entry = {"job_id": job_id, "space": space, "state": read.get("state")}
            if read.get("state") == "gone":
                # Closed before it could be read: settle it so it is not asked about again.
                job_store.add_activity(job_id, JobActivityInput(
                    kind="note", title=LEARNED_TITLE, external_id=f"learn/{space}", session="quick fill learn",
                    detail=f"Space {space} was closed before Harsh handed it back, so nothing was read.",
                ))
            if read.get("state") != "read":
                report.append(entry)
                continue
            filled = _filled_labels(detail)
            values = {label: value for label, value in (read.get("values") or {}).items()
                      if label and str(value).strip() and label not in filled}
            if not values and not read.get("submitted"):
                # Nothing he set yet: look again on the next pass.
                entry["learned"] = 0
                report.append(entry)
                continue
            job = job_store.get_job(job_id)
            data = _load()
            data[job_id] = {
                "company": job.company if job else "", "role": job.role if job else "",
                "space": space, "url": read.get("url", ""),
                "read_at": datetime.now(timezone.utc).isoformat(), "status": "pending", "values": values,
            }
            _save(data)
            job_store.add_activity(job_id, JobActivityInput(
                kind="note", title=LEARNED_TITLE, external_id=f"learn/{space}", session="quick fill learn",
                detail=(f"Read space {space} after Harsh handed it back. {len(values)} answers he set are "
                        "waiting for his OK in data/learned_answers.json: " + ("; ".join(values) or "none")
                        + ". Values are kept out of this note."),
            ))
            if read.get("submitted"):
                job_store.add_activity(job_id, JobActivityInput(
                    kind="note", title=SUBMITTED_TITLE, external_id=f"learn-submitted/{space}",
                    session="quick fill learn",
                    detail="The form page shows a thank you or submitted message. Check Gmail, then log "
                           "an applied activity if it is real.",
                ))
            entry.update(learned=len(values), submitted=bool(read.get("submitted")))
            report.append(entry)
        return report
    finally:
        _LOCK.release()


def list_learned(status: str = "pending") -> dict:
    return {job_id: entry for job_id, entry in _load().items() if not status or entry.get("status") == status}


def approve(job_id: str, labels: list[str] | None = None, *, answers_path: Path | None = None) -> dict:
    """Append the approved answers to the learned section of PERSONAL-ANSWERS.md."""
    data = _load()
    entry = data.get(job_id)
    if entry is None:
        raise LookupError("nothing learned for this dossier")
    chosen = {k: v for k, v in entry["values"].items() if labels is None or k in labels}
    path = answers_path or ANSWERS_PATH
    day = entry["read_at"][:10]
    lines = [f"\n### Learned from Harsh's form edits ({entry['company']}, approved {day})"]
    lines += [f"- {label}: {value}" for label, value in chosen.items()]
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    entry.update(status="approved", approved=sorted(chosen))
    _save(data)
    return {"job_id": job_id, "approved": len(chosen)}


class LearnTicker:
    """Runs learn_from_handoffs every QUICK_FILL_LEARN_MINUTES (default 10, 0 turns it off)."""

    def __init__(self, minutes: float | None = None):
        env = os.environ.get("QUICK_FILL_LEARN_MINUTES", "10")
        self.minutes = float(env) if minutes is None else minutes
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "LearnTicker":
        if self.minutes > 0:
            self._thread = threading.Thread(target=self._run, name="quick-fill-learn", daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self.minutes * 60):
            try:
                learn_from_handoffs()
            except Exception:  # a failed pass must not kill the ticker
                pass

    def stop(self) -> None:
        self._stop.set()
