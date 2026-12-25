// Which week or year the recap shows, and the two days a public picture of it compares.
// Days are calendar labels, `YYYY-MM-DD`, compared as text.

import { addDays } from '../../briefing/time';

export type PeriodKind = 'week' | 'year';

export interface Bounds {
  from: string;
  through: string;
}

/** The Monday to Sunday, or the calendar year, around a day: as `../periods` has them. */
export function boundsOf(kind: PeriodKind, day: string): Bounds {
  if (kind === 'year') {
    const year = day.slice(0, 4);
    return { from: `${year}-01-01`, through: `${year}-12-31` };
  }
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  const from = addDays(day, -((weekday + 6) % 7));
  return { from, through: addDays(from, 6) };
}

/** A day of the period before, or after. */
export function step(kind: PeriodKind, day: string, way: 'earlier' | 'later'): string {
  const { from, through } = boundsOf(kind, day);
  return way === 'earlier' ? addDays(from, -1) : addDays(through, 1);
}

/** The day before the period, and its last day or today, whichever comes first. */
export function endsOf({ from, through }: Bounds, today: string) {
  return { before: addDays(from, -1), after: through < today ? through : today };
}
