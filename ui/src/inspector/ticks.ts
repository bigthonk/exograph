// The ticks of the inspector's time-travel bar: the distinct dates on which the note's
// lines start or stop holding, oldest first (design spec 8.1, for one note), and the
// dates the bar accepts.

import type { ObsLine } from '../api/generated';
import { isNoteDate } from '../provenance';

/**
 * A line date as a day the bar can name: `2026` is 2026-01-01 and `2026-06` is
 * 2026-06-01, the first day of the period (contract 4.2). Undefined for anything else.
 */
export function dayOf(date: string | undefined): string | undefined {
  if (date === undefined || !isNoteDate(date)) return undefined;
  if (date.length === 4) return `${date}-01-01`;
  if (date.length === 7) return `${date}-01`;
  return date;
}

export function noteTicks(lines: readonly ObsLine[]): string[] {
  const dates = new Set<string>();
  for (const line of lines) {
    for (const date of [line.valid?.from, line.valid?.to, line.date]) {
      const day = dayOf(date);
      if (day) dates.add(day);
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

const RFC3339 = /^(\d{4}-\d{2}-\d{2})[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$/;

/** An `as_of` the inspector takes: a real day `YYYY-MM-DD`, or an RFC 3339 time (spec 2). */
export function isAsOf(value: string): boolean {
  if (value.length === 10) return isNoteDate(value);
  const day = RFC3339.exec(value)?.[1];
  return day !== undefined && isNoteDate(day);
}
