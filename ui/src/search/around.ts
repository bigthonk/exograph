// The code the reader shows around a match (design spec 8.2): the definition the match is
// in, or the lines near it. A hit is one line, which its result already shows.

import type { Lines, SymbolInfo } from '../api/generated';

/** The longest span shown. */
export const MOST_LINES = 36;
/** How far down a definition a match can be for it to be shown from its start. */
export const IN_SIGHT = 24;
/** Lines shown above a match that is further down, and around one in no definition. */
export const NEAR_LINES = 10;

export interface Around {
  /** The lines to show. */
  lines: Lines;
  /** The definition they are of, and all of its lines. */
  definition: { name: string; lines: Lines } | null;
}

/**
 * The lines to show around `match`, from the outline of its file there: the innermost
 * definition, or a part of it when it is long. The reader opens at the first of them, so
 * the match is among the 28 lines that a window of 390 by 844 pixels shows.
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
  const start = first - from < IN_SIGHT ? from : near;
  return { lines: [start, Math.max(last, Math.min(to, start + MOST_LINES - 1))], definition };
}
