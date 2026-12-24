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
  let pattern: RegExp;
  try {
    if (mode === 'regex') pattern = new RegExp(q, 'gi');
    else if (mode === 'literal') pattern = new RegExp(escapeRegExp(q), 'gi');
    else {
      // The longest first, or `f` would take the start of `f()`.
      const words = (scope === 'notes' ? noteWords : queryWords)(query)
        .sort((a, b) => b.length - a.length)
        .map(escapeRegExp);
      if (words.length === 0) return [{ text, hit: false }];
      pattern = new RegExp(`(${words.join('|')})`, 'gi');
    }
  } catch {
    return [{ text, hit: false }];
  }
  const parts: MarkedPart[] = [];
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const at = match.index;
    if (at > last) parts.push({ text: text.slice(last, at), hit: false });
    parts.push({ text: match[0], hit: true });
    last = at + match[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last), hit: false });
  return parts.length > 0 ? parts : [{ text, hit: false }];
}
