import type { MailDraft, MailLink, MailPreview } from "../api";

/** One link per line, `Label | https://...`. Blank lines are ignored. */
export function parseLinks(text: string): MailLink[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const at = line.indexOf("|");
      return at < 0
        ? { label: "", url: line }
        : { label: line.slice(0, at).trim(), url: line.slice(at + 1).trim() };
    });
}

export function linksToText(links: MailLink[]): string {
  return links.map((link) => `${link.label} | ${link.url}`).join("\n");
}

/** Addresses separated by commas, semicolons, spaces or new lines. */
export function splitAddresses(text: string): string[] {
  return text.split(/[\s,;]+/).map((item) => item.trim()).filter(Boolean);
}

export function describeDraft(draft: Pick<MailDraft, "to" | "attachments" | "links">): string {
  const parts = [draft.to.join(", ") || "no recipient"];
  if (draft.attachments.length) parts.push(`${draft.attachments.length} attachment${draft.attachments.length === 1 ? "" : "s"}`);
  if (draft.links.length) parts.push(`${draft.links.length} link${draft.links.length === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

/** The Send button works only for a clean preview of a draft that has not gone out. */
export function canSend(preview: MailPreview | null): boolean {
  return Boolean(preview && preview.sendable && preview.confirm_token && preview.draft_status === "draft");
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
