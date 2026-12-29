// What both halves of a linked line's row use: the row itself (CodeDetails.tsx), and the
// part of it that says whether the line still stands, which is fetched apart (RowStanding.tsx).

import { createContext, useCallback, useMemo, useState } from 'react';

import { currentDay, parseLine, textParts } from '../../provenance';
import type { Compared } from './anchors';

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
 * The day the rows of one list count from: the reader's, or the next where a line the
 * server dated shows that its day is ahead (`currentDay`). It is kept in one place, and
 * taken from the clock again whenever a row has read, so that no two rows of a page left
 * open over midnight count from different days. Null outside a list.
 */
export const ListDay = createContext<{
  day: string | null;
  /** A row has read: the days the server dated its lines with. */
  saw: (written: readonly string[]) => void;
}>({ day: null, saw: () => undefined });

export function useListDay() {
  const [known, setKnown] = useState(() => ({
    written: [] as readonly string[],
    day: currentDay([]),
  }));
  const saw = useCallback((more: readonly string[]) => {
    const now = new Date();
    setKnown((was) => {
      const fresh = [...new Set(more)].filter((day) => !was.written.includes(day));
      const written = fresh.length > 0 ? [...was.written, ...fresh] : was.written;
      const day = currentDay(written, now);
      return written === was.written && day === was.day ? was : { written, day };
    });
  }, []);
  return useMemo(() => ({ day: known.day, saw }), [known.day, saw]);
}

// ---- what the comparison of the code allows one to say ----
// Here and not with the part that is fetched: a row says it also when that part is missing.

const AS_IT_WAS = {
  symbol: 'The symbol is as it was',
  lines: 'The cited lines are as they were',
  blob: 'The file is as it was',
};
const CHANGED = {
  symbol: 'The symbol has changed',
  lines: 'The cited lines have changed',
  blob: 'The file has changed',
};

/**
 * What the comparison of the cited code with the newest indexed version allows one to
 * say, and what it does not. It names what was compared (`basis`): for a symbol the server
 * could not parse, and for an anchor to a whole file, that is the file, not the symbol.
 * Null when the chip says it all: the symbol or the cited lines are the same, and the line
 * is not replaced.
 */
export function codeText(compared: Compared, replaced: boolean): string | null {
  if (compared === undefined) {
    return 'How this code compares with what the line cited is not known here.';
  }
  if (compared === 'mixed') {
    return 'This line cites this file more than once, and the comparisons differ. Open the line to see each.';
  }
  const what = compared.basis === 'lines' ? 'them' : 'it';
  const cited = `${replaced ? 'the replaced line' : 'this line'} cited ${what}`;
  switch (compared.drift) {
    case 'none':
      if (replaced) {
        return `${AS_IT_WAS[compared.basis]} when ${cited}. Nothing here shows that the code follows the replacement.`;
      }
      return compared.basis === 'blob'
        ? `${AS_IT_WAS.blob} when ${cited}: the whole file was compared, not this symbol alone.`
        : null;
    case 'changed': {
      const whole =
        compared.basis === 'blob'
          ? ' Only the whole file was compared, so this symbol may be as it was.'
          : '';
      return `${CHANGED[compared.basis]} since ${cited}.${whole} Whether the code does what ${
        replaced ? 'the replacement' : 'the line'
      } says is not shown here.`;
    }
    case 'gone':
      return 'The code this line cited is no longer in the newest version the server has indexed.';
    case 'unresolved':
      return 'The version this line cited is not available here, so the code could not be compared.';
  }
}
