import assert from "node:assert/strict";
import test from "node:test";

import { canSend, describeDraft, formatBytes, linksToText, parseLinks, splitAddresses } from "../src/lib/outbox.ts";

test("links parse from label and url lines and round trip", () => {
  const links = parseLinks("GitHub | https://github.com/x\n\n  Site|https://x.dev  \nhttps://bare.dev");
  assert.deepEqual(links, [
    { label: "GitHub", url: "https://github.com/x" },
    { label: "Site", url: "https://x.dev" },
    { label: "", url: "https://bare.dev" },
  ]);
  assert.equal(linksToText(links.slice(0, 2)), "GitHub | https://github.com/x\nSite | https://x.dev");
});

test("addresses split on commas, semicolons and spaces", () => {
  assert.deepEqual(splitAddresses("a@x.com, b@y.com;c@z.com\nd@w.com"), ["a@x.com", "b@y.com", "c@z.com", "d@w.com"]);
  assert.deepEqual(splitAddresses("  "), []);
});

test("a draft describes its recipients, attachments and links", () => {
  assert.equal(describeDraft({ to: ["a@x.com"], attachments: ["r.pdf"], links: [] }), "a@x.com · 1 attachment");
  assert.equal(
    describeDraft({ to: ["a@x.com", "b@y.com"], attachments: ["a", "b"], links: [{ label: "g", url: "https://g.dev" }] }),
    "a@x.com, b@y.com · 2 attachments · 1 link",
  );
  assert.equal(describeDraft({ to: [], attachments: [], links: [] }), "no recipient");
});

test("send is allowed only for a sendable preview of an unsent draft", () => {
  const ok = { sendable: true, confirm_token: "abc", draft_status: "draft" } as never;
  assert.equal(canSend(ok), true);
  assert.equal(canSend(null), false);
  assert.equal(canSend({ ...(ok as object), sendable: false } as never), false);
  assert.equal(canSend({ ...(ok as object), confirm_token: "" } as never), false);
  assert.equal(canSend({ ...(ok as object), draft_status: "sent" } as never), false);
});

test("byte sizes read plainly", () => {
  assert.equal(formatBytes(900), "900 B");
  assert.equal(formatBytes(113754), "111 KB");
  assert.equal(formatBytes(3 * 1024 * 1024), "3.0 MB");
});
