import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, Copy, ExternalLink, Linkedin, Paperclip, Pencil, Plus, Send, Trash2 } from "lucide-react";
import type { Person } from "../types";
import {
  deleteMailDraft, getMailStatus, listMailAttachments, listMailDrafts, listMailEvents, previewMailDraft, saveMailDraft, sendMailDraft,
  updatePerson,
} from "../api";
import type { MailAttachment, MailDraft, MailDraftInput, MailEvent, MailPreview, MailStatus } from "../api";
import { canSend, describeDraft, formatBytes, linksToText, parseLinks, splitAddresses } from "../lib/outbox";
import { safeHref, toPersonInput } from "../lib/people";

interface Props {
  people: Person[];
  onChanged: () => void;
}

const EMPTY: MailDraftInput = {
  to: [], subject: "", body: "", cc: [], attachments: [], links: [], job_id: "", person_id: "", note: "",
};

const message = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export default function Outbox({ people, onChanged }: Props) {
  const [drafts, setDrafts] = useState<MailDraft[]>([]);
  const [files, setFiles] = useState<MailAttachment[]>([]);
  const [mailStatus, setMailStatus] = useState<MailStatus | null>(null);
  const [mailEvents, setMailEvents] = useState<MailEvent[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [preview, setPreview] = useState<MailPreview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<{ id?: string; input: MailDraftInput } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setDrafts(await listMailDrafts());
    } catch (err) {
      setError(message(err, "Failed to load drafts."));
    }
  }, []);

  useEffect(() => {
    void reload();
    listMailAttachments().then(setFiles).catch(() => setFiles([]));
    getMailStatus().then(setMailStatus).catch(() => setMailStatus(null));
    listMailEvents(25).then(setMailEvents).catch(() => setMailEvents([]));
  }, [reload]);

  const selected = useMemo(() => drafts.find((d) => d.id === selectedId) ?? null, [drafts, selectedId]);
  const waiting = drafts.filter((d) => d.status === "draft");
  const sent = drafts.filter((d) => d.status === "sent");

  // Every selection, and every saved edit, asks the server for a fresh preview and token.
  useEffect(() => {
    setPreview(null);
    setPreviewError("");
    if (!selected) return;
    let live = true;
    previewMailDraft(selected.id)
      .then((p) => live && setPreview(p))
      .catch((err) => live && setPreviewError(message(err, "Could not preview this draft.")));
    return () => { live = false; };
  }, [selected?.id, selected?.updated_at]);

  const save = async () => {
    if (!editing) return;
    setBusy(true);
    setError("");
    try {
      const saved = await saveMailDraft(editing.input, editing.id);
      setEditing(null);
      await reload();
      setSelectedId(saved.id);
    } catch (err) {
      setError(message(err, "Failed to save the draft."));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (draft: MailDraft) => {
    if (!window.confirm(`Delete the draft "${draft.subject}"?`)) return;
    try {
      await deleteMailDraft(draft.id);
      if (selectedId === draft.id) setSelectedId(null);
      await reload();
    } catch (err) {
      setError(message(err, "Failed to delete the draft."));
    }
  };

  const send = async () => {
    if (!selected || !preview || !canSend(preview)) return;
    if (!window.confirm(`Send this email to ${preview.to.join(", ")}?\n\nSubject: ${preview.subject}\nIt cannot be taken back.`)) return;
    setBusy(true);
    setError("");
    try {
      await sendMailDraft(selected.id, preview.confirm_token);
      await reload();
      onChanged();
    } catch (err) {
      setError(message(err, "Failed to send the email."));
      await reload();
    } finally {
      setBusy(false);
    }
  };

  // LinkedIn messages are sent in Ego Lite at a human pace; the screen shows the queue
  // and records the result.
  const linkedin = useMemo(
    () => people.filter((p) => p.message && ["approved", "queued"].includes(p.status))
      .sort((a, b) => (a.status === "approved" ? 0 : 1) - (b.status === "approved" ? 0 : 1) || a.company.localeCompare(b.company)),
    [people],
  );

  const setStatus = async (person: Person, status: string) => {
    setBusy(true);
    setError("");
    try {
      await updatePerson(person.id, { ...toPersonInput(person), status });
      onChanged();
    } catch (err) {
      setError(message(err, "Failed to update the contact."));
    } finally {
      setBusy(false);
    }
  };

  const copy = async (person: Person) => {
    try {
      await navigator.clipboard.writeText(person.message);
      setCopiedId(person.id);
      setTimeout(() => setCopiedId(null), 1500);
    } catch {
      setError("Could not copy. Select the message and copy it by hand.");
    }
  };

  const field = "jm-input w-full";
  const row = (draft: MailDraft) => (
    <li key={draft.id}>
      <button type="button" onClick={() => setSelectedId(draft.id)} aria-current={draft.id === selectedId}
        className={`w-full rounded-lg px-3 py-2 text-left transition-colors ${draft.id === selectedId ? "bg-zinc-800 text-white ring-1 ring-inset ring-zinc-500 shadow-sm" : "text-zinc-300 hover:bg-zinc-800/60 hover:text-white"}`}>
        <div className="truncate text-sm font-semibold text-white">{draft.subject || "No subject"}</div>
        <div className="truncate text-xs text-zinc-400">{describeDraft(draft)}</div>
      </button>
    </li>
  );

  return (
    <div className="space-y-6">
      {error && (
        <p role="alert" className="rounded-lg border border-rose-700 bg-rose-950/40 px-3 py-2 text-sm text-rose-200">{error}</p>
      )}

      <section aria-labelledby="outbox-email" className="space-y-3">
        <div className="flex items-center gap-2">
          <h2 id="outbox-email" className="text-sm font-medium text-zinc-100">Email</h2>
          <span className="text-sm text-zinc-400">{waiting.length} to review</span>
          <button type="button" className="jm-btn-primary ml-auto" onClick={() => setEditing({ input: { ...EMPTY } })}>
            <Plus className="h-3.5 w-3.5" aria-hidden /> New email
          </button>
        </div>

        <div className="grid gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <div className="jm-panel p-2">
            {drafts.length === 0 ? (
              <p className="p-4 text-sm text-zinc-500">No drafts yet. Click New email, or ask Claude to queue one.</p>
            ) : (
              <>
                <ul className="space-y-0.5">{waiting.map(row)}</ul>
                {sent.length > 0 && (
                  <>
                    <p className="px-3 pb-1 pt-3 text-xs text-zinc-500">Sent</p>
                    <ul className="space-y-0.5 opacity-70">{sent.map(row)}</ul>
                  </>
                )}
              </>
            )}
          </div>

          <div className="jm-panel min-h-[12rem] p-4">
            {!selected ? (
              <p className="text-sm text-zinc-500">Pick a draft to see exactly what will be sent.</p>
            ) : (
              <div className="space-y-3">
                <div className="space-y-1 text-sm">
                  <div><span className="text-zinc-500">To </span><span className="text-zinc-100">{selected.to.join(", ")}</span></div>
                  {selected.cc.length > 0 && <div><span className="text-zinc-500">Cc </span>{selected.cc.join(", ")}</div>}
                  <div><span className="text-zinc-500">Subject </span><span className="font-medium text-zinc-100">{selected.subject}</span></div>
                </div>

                {previewError && (
                  <p role="alert" className="rounded-lg border border-amber-700 bg-amber-950/40 px-3 py-2 text-sm text-amber-100">
                    {previewError}
                  </p>
                )}
                {preview && (
                  <>
                    <iframe title="Email preview" sandbox="" srcDoc={`<body style="margin:0;padding:16px;background:#f5f5f4">${preview.html}</body>`}
                      className="h-80 w-full rounded-lg border border-zinc-800 bg-white" />
                    {preview.attachments.length > 0 && (
                      <ul className="flex flex-wrap gap-2 text-xs text-zinc-300">
                        {preview.attachments.map((a) => (
                          <li key={a.name} className="inline-flex items-center gap-1 rounded-full border border-zinc-700 bg-zinc-900 px-2 py-0.5">
                            <Paperclip className="h-3 w-3" aria-hidden /> {a.name} · {formatBytes(a.bytes)}
                          </li>
                        ))}
                      </ul>
                    )}
                    {preview.already_sent && (
                      <p className="text-sm text-amber-200">This subject was already sent to one of these recipients.</p>
                    )}
                  </>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  {selected.status === "sent" ? (
                    <span className="jm-badge">Sent {selected.sent_at ? new Date(selected.sent_at).toLocaleString() : ""}</span>
                  ) : (
                    <>
                      <button type="button" className="jm-btn-primary" disabled={busy || !canSend(preview)} onClick={() => void send()}>
                        <Send className="h-3.5 w-3.5" aria-hidden /> Send email
                      </button>
                      <button type="button" className="jm-btn-secondary" disabled={busy}
                        onClick={() => setEditing({ id: selected.id, input: {
                          to: selected.to, subject: selected.subject, body: selected.body, cc: selected.cc,
                          attachments: selected.attachments, links: selected.links, job_id: selected.job_id,
                          person_id: selected.person_id, note: selected.note } })}>
                        <Pencil className="h-3.5 w-3.5" aria-hidden /> Edit
                      </button>
                      <button type="button" className="jm-btn-secondary ml-auto" disabled={busy} onClick={() => void remove(selected)}
                        aria-label="Delete this draft">
                        <Trash2 className="h-3.5 w-3.5" aria-hidden />
                      </button>
                    </>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>

        {(mailStatus || mailEvents.length > 0) && (
          <section className="jm-panel space-y-2 p-4" aria-label="Mail sync and log">
            <div className="flex flex-wrap items-center gap-2 border-b border-zinc-800 pb-2">
              <h3 className="text-sm font-semibold text-zinc-100">Mail sync and log</h3>
              {mailStatus?.runs?.[0] && (
                <span className="ml-auto text-xs text-zinc-400">
                  Latest sync: {mailStatus.runs[0].status}
                  {mailStatus.runs[0].created_at ? ` · ${new Date(mailStatus.runs[0].created_at).toLocaleString()}` : ""}
                </span>
              )}
            </div>
            {mailEvents.length === 0 ? (
              <p className="text-xs text-zinc-400">No mail events recorded yet.</p>
            ) : (
              <ul className="divide-y divide-zinc-800 text-sm">
                {mailEvents.map((ev, idx) => (
                  <li key={ev.id ?? idx} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2">
                    <span className="font-medium text-zinc-100">{ev.company || ev.from || "Mail"}</span>
                    {ev.outcome && <span className="jm-badge">{ev.outcome}</span>}
                    {ev.status && <span className="text-xs text-zinc-400">{ev.status}</span>}
                    {ev.subject && <span className="min-w-0 flex-1 truncate text-xs text-zinc-300">{ev.subject}</span>}
                    {(ev.received_at || ev.created_at) && (
                      <span className="ml-auto text-xs text-zinc-400">
                        {new Date(ev.received_at || ev.created_at || "").toLocaleDateString()}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
      </section>

      <section aria-labelledby="outbox-linkedin" className="space-y-3">
        <div className="flex items-center gap-2">
          <h2 id="outbox-linkedin" className="text-sm font-medium text-zinc-100">LinkedIn</h2>
          <span className="text-sm text-zinc-400">{linkedin.length} ready, sent in Ego Lite at a human pace, 12 a session at most</span>
        </div>
        {linkedin.length === 0 ? (
          <div className="jm-panel p-4 text-sm text-zinc-500">No approved messages waiting.</div>
        ) : (
          <ul className="space-y-2">
            {linkedin.map((p) => (
              <li key={p.id} className="jm-panel space-y-2 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-zinc-100">{p.name}</span>
                  <span className="text-sm text-zinc-400">{p.title} · {p.company}</span>
                  <span className="jm-badge">{p.status === "approved" ? "Approved" : "To approve"}</span>
                </div>
                <p className="text-sm leading-relaxed text-zinc-300">{p.message}</p>
                <div className="flex flex-wrap gap-2">
                  {p.status === "queued" && (
                    <button type="button" className="jm-btn-primary h-8 px-2 text-xs" disabled={busy} onClick={() => void setStatus(p, "approved")}>
                      <Check className="h-3.5 w-3.5" aria-hidden /> Approve
                    </button>
                  )}
                  {safeHref(p.linkedin_url) && (
                    <a className="jm-btn-secondary h-8 px-2 text-xs" href={safeHref(p.linkedin_url)!} target="_blank" rel="noopener noreferrer">
                      <Linkedin className="h-3.5 w-3.5" aria-hidden /> Open <ExternalLink className="h-3 w-3" aria-hidden />
                    </a>
                  )}
                  <button type="button" className="jm-btn-secondary h-8 px-2 text-xs" onClick={() => void copy(p)}>
                    <Copy className="h-3.5 w-3.5" aria-hidden /> {copiedId === p.id ? "Copied" : "Copy message"}
                  </button>
                  {p.status === "approved" && (
                    <button type="button" className="jm-btn-secondary h-8 px-2 text-xs" disabled={busy} onClick={() => void setStatus(p, "sent")}>
                      Mark sent
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {editing && (
        <div role="dialog" aria-modal="true" aria-label="Email draft"
          className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 p-4">
          <div className="jm-panel w-full max-w-2xl space-y-3 p-5">
            <h3 className="text-sm font-medium text-zinc-100">{editing.id ? "Edit email" : "New email"}</h3>
            <label className="block text-xs text-zinc-400">To
              <input className={field} value={editing.input.to.join(", ")} placeholder="name@company.com"
                onChange={(e) => setEditing({ ...editing, input: { ...editing.input, to: splitAddresses(e.target.value) } })} />
            </label>
            <label className="block text-xs text-zinc-400">Subject
              <input className={field} value={editing.input.subject} placeholder="AI Software Engineer, Harsh Saw"
                onChange={(e) => setEditing({ ...editing, input: { ...editing.input, subject: e.target.value } })} />
            </label>
            <label className="block text-xs text-zinc-400">Message
              <textarea className={`${field} h-48 font-mono text-xs`} value={editing.input.body}
                onChange={(e) => setEditing({ ...editing, input: { ...editing.input, body: e.target.value } })} />
            </label>
            <p className="text-xs text-zinc-500">
              Optional markup: **bold**, a line starting with "&gt; " for a quiet quote, two to four lines of
              "figure | what it is" for a row of figures, a paragraph starting with "P.S." for a small note.
            </p>
            <label className="block text-xs text-zinc-400">Link buttons, one per line as Label | https://...
              <textarea className={`${field} h-20 font-mono text-xs`} value={linksToText(editing.input.links)}
                onChange={(e) => setEditing({ ...editing, input: { ...editing.input, links: parseLinks(e.target.value) } })} />
            </label>
            <fieldset className="space-y-1">
              <legend className="text-xs text-zinc-400">Attachments</legend>
              {files.length === 0 && <p className="text-xs text-zinc-500">No files in the data folder yet.</p>}
              {files.map((f) => (
                <label key={f.path} className="flex items-center gap-2 text-sm text-zinc-200">
                  <input type="checkbox" checked={editing.input.attachments.includes(f.path)}
                    onChange={(e) => setEditing({ ...editing, input: { ...editing.input, attachments: e.target.checked
                      ? [...editing.input.attachments, f.path] : editing.input.attachments.filter((x) => x !== f.path) } })} />
                  {f.name} <span className="text-xs text-zinc-500">{formatBytes(f.bytes)}</span>
                </label>
              ))}
            </fieldset>
            <div className="flex justify-end gap-2">
              <button type="button" className="jm-btn-secondary" onClick={() => setEditing(null)}>Cancel</button>
              <button type="button" className="jm-btn-primary" disabled={busy || editing.input.to.length === 0 || !editing.input.subject.trim()}
                onClick={() => void save()}>Save draft</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
