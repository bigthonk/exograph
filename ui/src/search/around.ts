// The code the reader shows around a match (design spec 8.2): the definition the match is
// in, or the lines near it. A hit is one line, which its result already shows.

import type { Lines, SymbolInfo } from '../api/generated';

/** The longest span shown: with it, a window 900 pixels high still holds the last line. */
export const MOST_LINES = 36;
/** Lines shown on each side of a match in no definition, and above one in a long one. */
export const NEAR_LINES = 10;

export interface Around {
  /** The lines to show. */
  lines: Lines;
  /** The definition they are of, and all of its lines. */
  definition: { name: string; lines: Lines } | null;
}

/**
 * The lines to show around `match`, from the outline of its file there: all of the
 * innermost definition, or the part of a long one that holds the match.
 */
export function linesAround(match: Lines, outline: readonly SymbolInfo[]): Around {
  const [first, last] = match;
  let definition: Around['definition'] = null;
  for (const { loc, name } of outline) {
    const at = loc.lines;
    // A field or a constant on one line shows no more than the match does.
    if (!at || at[0] === at[1] || at[0] > first || at[1] < last) continue;
    if (definition && definition.lines[1] - definition.lines[0] < at[1] - at[0]) continue;
    definition = { name: loc.symbol ?? name, lines: at };
  }
  const near = Math.max(1, first - NEAR_LINES);
  // The server ends a span at the end of the file.
  if (!definition) return { lines: [near, last + NEAR_LINES], definition };
  const [from, to] = definition.lines;
  if (to - from < MOST_LINES) return { lines: definition.lines, definition };
  // From near the match, not up from the end: on a phone it would be below the fold.
  const start = Math.max(from, near);
  return { lines: [start, Math.max(last, Math.min(to, start + MOST_LINES - 1))], definition };
}
