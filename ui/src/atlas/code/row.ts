// What both halves of a linked line's row use: the row itself (CodeDetails.tsx), and the
// part of it that says whether the line still stands, which is fetched apart (RowStanding.tsx).

import { createContext, useCallback, useMemo, useState } from 'react';

import { parseLine, textParts } from '../../provenance';

export const LINK_TEXT =
  'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover break-words';

export function noteName(note: string): string {
  return (note.split('/').pop() ?? note).replace(/\.md$/, '');
}

/** What a line says, without the anchors: the place they name is the one shown. */
export function wording(raw: string): string {
  return textParts(parseLine(raw).body)
    .filter((part) => part.kind !== 'anchor')
    .map((part) => part.text)
    .join('')
    .trim();
}

/** When a linked line is asked whether a newer one replaces it: at once, or on request. */
export type Check = 'now' | 'on request';

export const UNKNOWN = 'Whether a newer line replaces this one is not known.';

/** Said when the part that asks could not be fetched. */
export const UNLOADED =
  'This part of the page could not be loaded. Load the page again to try once more.';

/**
 * The days the server dated lines with, in all that the rows of one list have read. The
 * server's day may be ahead of the reader's (`currentDay`), and what one row learned of it
 * holds for the others: all of them count from one day.
 */
export const ServerDays = createContext<{
  days: readonly string[];
  saw: (days: readonly string[]) => void;
}>({ days: [], saw: () => undefined });

export function useServerDays() {
  const [days, setDays] = useState<readonly string[]>([]);
  const saw = useCallback((more: readonly string[]) => {
    setDays((known) => {
      const fresh = [...new Set(more)].filter((day) => !known.includes(day));
      return fresh.length > 0 ? [...known, ...fresh] : known;
    });
  }, []);
  return useMemo(() => ({ days, saw }), [days, saw]);
}
