// How the palette ranks commands against what was typed: every typed character must
// appear in order (a subsequence) in the title or a keyword; earlier, contiguous and
// word-start matches rank higher. Pure, so it is tested on its own.

import type { Command } from './types';

/** The score of `text` for `query`, higher is better; null when it does not match. */
export function score(query: string, text: string): number | null {
  const q = query.trim().toLowerCase();
  const t = text.toLowerCase();
  if (!q) return 0;
  if (t === q) return 1000;
  if (t.startsWith(q)) return 800 - t.length;
  const at = t.indexOf(q);
  if (at >= 0) return 600 - at;
  let total = 0;
  let from = 0;
  let run = 0;
  for (const ch of q) {
    if (ch === ' ') continue;
    const i = t.indexOf(ch, from);
    if (i < 0) return null;
    const wordStart = i === 0 || /[\s\-_/.:]/.test(t.charAt(i - 1));
    run = i === from ? run + 1 : 0;
    total += 10 + run * 5 + (wordStart ? 15 : 0) - Math.min(i - from, 10);
    from = i + 1;
  }
  return total;
}

/** Scores from here up are the typed text as it stands, not scattered letters. */
export const WHOLE_MATCH = 500;

/** The commands that match `query` with their scores, best first; all, in order, when it is empty. */
export function rankScored(
  commands: readonly Command[],
  query: string,
): Array<{ command: Command; score: number }> {
  if (!query.trim()) return commands.map((command) => ({ command, score: 0 }));
  const scored: Array<{ command: Command; score: number; index: number }> = [];
  commands.forEach((command, index) => {
    const best = [command.title, ...(command.keywords ?? [])]
      .map((text) => score(query, text))
      .reduce<number | null>((a, b) => (b === null ? a : a === null ? b : Math.max(a, b)), null);
    if (best !== null) scored.push({ command, score: best, index });
  });
  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.map(({ command, score }) => ({ command, score }));
}

/** The commands that match `query`, best first; all of them, in order, when it is empty. */
export function rank(commands: readonly Command[], query: string): Command[] {
  return rankScored(commands, query).map((s) => s.command);
}
