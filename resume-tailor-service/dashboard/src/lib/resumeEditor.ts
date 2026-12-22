export interface DiffToken {
  kind: "same" | "add" | "del";
  text: string;
}

function tokenize(text: string): string[] {
  const clean = (text || "").replace(/\*\*/g, "").trim();
  if (!clean) return [];
  return clean.split(/\s+/);
}

/**
 * Word-level LCS diff between original bank text and an edited variation.
 * Strips `**` emphasis markers so comparisons focus on wording changes.
 */
export function wordDiff(original: string, edited: string): DiffToken[] {
  const a = tokenize(original);
  const b = tokenize(edited);
  if (a.length === 0 && b.length === 0) return [];
  if (a.length === 0) return b.map((text) => ({ kind: "add", text }));
  if (b.length === 0) return a.map((text) => ({ kind: "del", text }));

  const n = a.length;
  const m = b.length;
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      if (a[i] === b[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
      else dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const out: DiffToken[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      out.push({ kind: "same", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ kind: "del", text: a[i] });
      i++;
    } else {
      out.push({ kind: "add", text: b[j] });
      j++;
    }
  }
  while (i < n) out.push({ kind: "del", text: a[i++] });
  while (j < m) out.push({ kind: "add", text: b[j++] });
  return out;
}

export function toggleBulletId(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id];
}

export function moveBulletId(ids: string[], id: string, dir: -1 | 1): string[] {
  const idx = ids.indexOf(id);
  if (idx < 0) return ids;
  const target = idx + dir;
  if (target < 0 || target >= ids.length) return ids;
  const next = [...ids];
  [next[idx], next[target]] = [next[target], next[idx]];
  return next;
}

/**
 * Store a bullet override only when the text differs from the canonical bank bullet.
 * Resets/removes the override when blank or matching the original.
 */
export function applyBulletOverride(
  overrides: Record<string, string>,
  id: string,
  originalText: string,
  nextText: string
): Record<string, string> {
  const next = { ...overrides };
  if (nextText.trim() === "" || nextText.trim() === originalText.trim()) {
    delete next[id];
  } else {
    next[id] = nextText;
  }
  return next;
}
