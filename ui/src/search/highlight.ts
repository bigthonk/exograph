// Marks the matched words of a snippet. The mark uses --mark-bg / --mark-fg.

import { noteWords, queryWords } from './words';

export interface MarkedPart {
  text: string;
  hit: boolean;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** Splits `text` so query words (or the literal) can be wrapped in a mark. */
export function markParts(
  text: string,
  query: string,
  mode: 'words' | 'literal' | 'regex',
  scope: 'code' | 'notes' | 'commits' | 'diffs',
): MarkedPart[] {
  const q = mode === 'words' ? query : query.trim();
  if (!q || !text) return [{ text, hit: false }];
  let patterns: RegExp[];
  try {
    if (mode === 'regex') patterns = [new RegExp(q, 'gi')];
    else {
      const words = mode === 'literal' ? [q] : (scope === 'notes' ? noteWords : queryWords)(query);
      patterns = [...new Set(words)].map((word) => new RegExp(escapeRegExp(word), 'gi'));
    }
  } catch {
    return [{ text, hit: false }];
  }
  // Each word by itself: `foo.bar` and `bar()` share a part of `foo.bar()`.
  const found = patterns.flatMap((pattern) =>
    Array.from(text.matchAll(pattern), (match) => ({
      from: match.index,
      to: match.index + match[0].length,
    })),
  );
  found.sort((a, b) => a.from - b.from);
  const marks: { from: number; to: number }[] = [];
  for (const range of found) {
    const before = marks[marks.length - 1];
    if (before && range.from < before.to) before.to = Math.max(before.to, range.to);
    else if (range.to > range.from) marks.push(range);
  }
  const parts: MarkedPart[] = [];
  let last = 0;
  for (const { from, to } of marks) {
    if (from > last) parts.push({ text: text.slice(last, from), hit: false });
    parts.push({ text: text.slice(from, to), hit: true });
    last = to;
  }
  if (last < text.length) parts.push({ text: text.slice(last), hit: false });
  return parts;
}
