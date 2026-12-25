// Which days a history shows. Between two days of change nothing differs, so frames are
// spent on days of change only, and a long quiet period costs none.

import { isDay } from '../model';

const DAY_MS = 86_400_000;

/** The day before `day`. */
export function dayBefore(day: string): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) - DAY_MS).toISOString().slice(0, 10);
}

/**
 * At most `max` days, oldest first: both ends of the range, and the days of change between
 * them. When there are more of those than room, every so many of them, so each step leaves
 * out about as many. With room for one day, it is the last.
 */
export function sampleDays(
  from: string,
  to: string,
  changes: readonly string[],
  max: number,
): string[] {
  if (from === to || max <= 1) return [to];
  const inside = daysWithin(changes, from, to).filter((day) => day !== from && day !== to);
  const room = max - 2;
  const picked =
    inside.length <= room
      ? inside
      : Array.from(
          { length: room },
          (_, i) => inside[Math.floor(((i + 1) * inside.length) / (room + 1))] ?? to,
        );
  return [from, ...picked, to];
}

/** The days among `dates` from `from` to `to`, once each, oldest first. */
export function daysWithin(dates: Iterable<string>, from: string, to: string): string[] {
  return [...new Set(dates)].filter((day) => isDay(day) && day >= from && day <= to).sort();
}

/** How many days of change lie before each of `days` and after the one before it. */
export function skippedBefore(days: readonly string[], changes: readonly string[]): number[] {
  return days.map((day, i) => {
    const previous = days[i - 1];
    return changes.filter((c) => c < day && (previous === undefined || c > previous)).length;
  });
}
