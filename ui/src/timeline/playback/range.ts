// What a timelapse is of when it opens: the vault in view, or all of them, from the day the
// scrubber shows, or the first date of the map, to today.

import type { HistoryScope, TimeMeaning } from '../history';
import { isDay } from '../model';

/** What the reader asks the history reader for. */
export interface Ask {
  scope: HistoryScope;
  from: string;
  to: string;
  time: TimeMeaning;
}

/** A scope to choose, with its name. */
export interface Choice {
  label: string;
  scope: HistoryScope;
}

/** The scopes offered, the one to start with first: never a vault the viewer cannot read. */
export function choicesFor(
  readable: readonly string[],
  at: { vault: string | null; folder: string | null },
): Choice[] {
  const one = (vault: string): Choice => ({ label: vault, scope: { vaults: [vault] } });
  const here = at.vault !== null && readable.includes(at.vault) ? at.vault : null;
  const all: Choice[] =
    readable.length > 1
      ? [
          {
            label: `All ${String(readable.length)} vaults`,
            scope: { vaults: readable },
          },
        ]
      : [];
  const others = readable.filter((vault) => vault !== here).map(one);
  if (here === null) return [...all, ...others];
  const folder: Choice[] = at.folder
    ? [
        {
          label: `The folder ${at.folder} of ${here}`,
          scope: { vaults: [here], folder: at.folder },
        },
      ]
    : [];
  return [one(here), ...folder, ...all, ...others];
}

/** From the day in view, unless it is still to come, or the first of `ticks`, to `today`. */
export function rangeFor(ticks: readonly string[], day: string | null, today: string) {
  const first = ticks.find((tick) => isDay(tick) && tick <= today);
  const from = day !== null && isDay(day) && day <= today ? day : (first ?? today);
  return { from, to: today };
}

/** Why two days make no range; null when they do. */
export function rangeProblem(from: string, to: string): string | null {
  if (!isDay(from) || !isDay(to)) return 'Choose a first and a last day.';
  return from > to ? 'The first day is after the last.' : null;
}
