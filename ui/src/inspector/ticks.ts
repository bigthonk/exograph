// The ticks of the inspector's time-travel bar: the distinct dates on which the note's
// lines start or stop holding, oldest first (design spec 8.1, for one note).

import type { ObsLine } from '../api/generated';

const DAY = /^\d{4}-\d{2}-\d{2}$/;

export function noteTicks(lines: readonly ObsLine[]): string[] {
  const dates = new Set<string>();
  for (const line of lines) {
    for (const date of [line.valid?.from, line.valid?.to, line.date]) {
      if (date && DAY.test(date)) dates.add(date);
    }
  }
  return [...dates].sort();
}

/** The tick at or before `asOf`, as an index into `ticks`; `ticks.length` is Now. */
export function tickIndex(ticks: readonly string[], asOf: string | undefined): number {
  if (!asOf) return ticks.length;
  let index = 0;
  for (let i = 0; i < ticks.length; i += 1) {
    if ((ticks[i] ?? '') <= asOf.slice(0, 10)) index = i;
  }
  return index;
}
