// The two times of a line, kept apart (eval/time_axes): when it was written down, and
// when it applies. The briefing reports on a window of days, and a line can fall into it
// by either time. A line written down this week that has applied since February is an
// observation added late; a line written down in February that starts to apply today is
// a change effective today. Neither date is ever filled in from the other, and a date
// the line does not carry stays unknown.
//
// Pure functions, no React. Days are `YYYY-MM-DD`, compared as text.

import type { ObsLine } from '../api/generated';
import { isNoteDate } from '../provenance';

/** The days the briefing reports on, both included. */
export interface Window {
  since: string;
  today: string;
}

/** Whether `text` is a real day, `YYYY-MM-DD`. */
export function isDay(text: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(text) && isNoteDate(text);
}

/** The day `days` after `day` (before it, when negative). */
export function addDays(day: string, days: number): string {
  const at = new Date(`${day}T00:00:00Z`);
  at.setUTCDate(at.getUTCDate() + days);
  return at.toISOString().slice(0, 10);
}

/**
 * The days a date of a note line covers: a day is itself, `2026-03` the whole month and
 * `2026` the whole year (a stamp or an observation date may be either, contract 4.2).
 * Undefined when it is no date.
 */
export function daysOf(date: string): { first: string; last: string } | undefined {
  if (!isNoteDate(date)) return undefined;
  const [year = '', month, day] = date.split('-');
  if (day !== undefined) return { first: date, last: date };
  if (month === undefined) return { first: `${year}-01-01`, last: `${year}-12-31` };
  // Day 0 of the next month is the last day of this one.
  const last = new Date(Date.UTC(Number(year), Number(month), 0)).toISOString().slice(0, 10);
  return { first: `${date}-01`, last };
}

/**
 * Where a date stands to the window. `unknown` is a date the line does not carry, and
 * also a month or a year that begins before the window and ends inside or after it: its
 * days cannot be told apart, so nothing is claimed.
 */
export type Placement = 'before' | 'within' | 'after' | 'unknown';

export function place(date: string | undefined, window: Window): Placement {
  const days = date === undefined ? undefined : daysOf(date);
  if (!days) return 'unknown';
  if (days.last < window.since) return 'before';
  if (days.first > window.today) return 'after';
  return days.first >= window.since && days.last <= window.today ? 'within' : 'unknown';
}

/** Why a line is in the briefing's window. */
export type ChangeKind =
  /** Written down in the window; it has applied since before it. */
  | 'late'
  /** Written down in the window, and it started to apply in it. */
  | 'new'
  /** Written down in the window; it starts to apply after today. */
  | 'scheduled'
  /** Written down in the window; no date says when it applies. */
  | 'recorded'
  /** It started to apply in the window; it was written down before, or nothing says when. */
  | 'effective'
  /** One of its dates is in the window, and it no longer applies; no line replaces it. */
  | 'ended'
  /**
   * One of its dates is in the window, it no longer applies, and a line replaces it. The
   * briefing lists it only when that line is not listed itself (digest.ts): one in
   * another folder or vault, in a note that was not read, or old news itself.
   */
  | 'replaced';

type Timed = Pick<ObsLine, 'written' | 'valid' | 'superseded_by'>;

/**
 * Why `line` belongs in the window, or undefined when neither of its times puts it
 * there. Write time decides first: what was written down since the last visit is news
 * whatever day it applies from, and the kind then says which of the two it is. A line
 * that no longer applies today says that instead, whichever date put it in the window:
 * "new" or "now in effect" would be false of it.
 *
 * The effective range is always days: the server answers `@effective:2026-03` as its
 * first day and an end as the first day after it. A stamp can be a month or a year.
 *
 * `phase` says where the line is in its own life today, for a caller that knows more than
 * the line's dates (digest.ts: what replaces it, and from when). It defaults to what the
 * dates say.
 */
export function changeKind(
  line: Timed,
  window: Window,
  phase: Phase = phaseOf(line, window.today),
): ChangeKind | undefined {
  const from = place(line.valid?.from, window);
  const held =
    place(line.written, window) === 'within' ||
    from === 'within' ||
    place(line.valid?.to, window) === 'within';
  if (!held) return undefined;
  if (phase === 'ended') {
    return (line.superseded_by?.length ?? 0) > 0 ? 'replaced' : 'ended';
  }
  if (place(line.written, window) !== 'within') return 'effective';
  if (from === 'before') return 'late';
  if (from === 'within') return 'new';
  if (from === 'after') return 'scheduled';
  return 'recorded';
}

/**
 * Where a line is in its own life today, whatever the window: not in effect yet, ended,
 * or neither. A seen mark on a change is kept under it, so that the mark holds while the
 * window moves and lapses when the line itself moves on.
 */
export type Phase = 'scheduled' | 'current' | 'ended';

/**
 * The phase a line's own dates give. The digest decides it with what replaces the line as
 * well (digest.ts, `phaseNow`); this is the answer when nothing replaces it.
 */
export function phaseOf(line: Pick<ObsLine, 'valid'>, today: string): Phase {
  const to = line.valid?.to === undefined ? undefined : daysOf(line.valid.to);
  // The end is exclusive (contract 4.2): on that day the line no longer applies.
  if (to && to.last <= today) return 'ended';
  const from = line.valid === undefined ? undefined : daysOf(line.valid.from);
  return from && from.first > today ? 'scheduled' : 'current';
}

/**
 * Why nothing can say whether `line` was written down in the window, or undefined when
 * something can. It has no stamp, or one that names only a month or a year around the
 * window's edge, and its effective dates do not put it in the window either. Such a line
 * is counted, never listed as a change and never passed over as old.
 */
export function unplacedWhy(line: Timed, window: Window): string | undefined {
  if (changeKind(line, window) !== undefined) return undefined;
  if (line.written === undefined) return 'no stamp';
  return place(line.written, window) === 'unknown'
    ? `stamped ${line.written}, which is not a day`
    : undefined;
}

export function unplaced(line: Timed, window: Window): boolean {
  return unplacedWhy(line, window) !== undefined;
}

/** The two or three words a change is labelled with. */
export const CHANGE_WORDS: Record<ChangeKind, string> = {
  late: 'Added late',
  new: 'New',
  scheduled: 'Starts later',
  recorded: 'Written down',
  effective: 'Now in effect',
  ended: 'Ended',
  replaced: 'Replaced',
};

/**
 * What the kind means for this line, in a sentence or two that name both times. `from`
 * and `to` are the effective range; a line the window holds by write time alone has
 * `written`.
 */
export function changeText(
  kind: ChangeKind,
  line: Timed,
  window: Window,
  /** For a replaced line with no known end: the line that replaces it was not read. */
  unread = false,
): string {
  const written = line.written;
  const { from, to } = line.valid ?? {};
  const noted = written
    ? `It was written down on ${written}.`
    : 'Nothing says when it was written down.';
  // "Earlier" only where the stamp is a day before the window: a month or a year around
  // its edge may be inside it.
  const earlier =
    written === undefined
      ? noted
      : place(written, window) === 'before'
        ? `It was written down earlier, on ${written}.`
        : place(written, window) === 'unknown'
          ? `Its stamp, ${written}, does not say to the day when it was written down.`
          : noted;
  switch (kind) {
    case 'late':
      return `Added late: it has applied since ${from ?? 'an earlier day'}, and was written down on ${written ?? 'a later day'}. It is not a change that starts now.`;
    case 'new':
      return from === window.today
        ? `New, and in effect from today. ${noted}`
        : `New: in effect since ${from ?? 'a day in this window'}. ${noted}`;
    case 'scheduled':
      return `Not in effect yet: it starts on ${from ?? 'a later day'}. ${noted}`;
    case 'recorded':
      return `${noted} No date says when it applies.`;
    case 'effective':
      return from === window.today
        ? `In effect from today. ${earlier}`
        : `In effect since ${from ?? 'a day in this window'}. ${earlier}`;
    case 'ended':
      return `It stopped applying on ${to ?? 'a day in this window'}, with no line in its place. ${noted}`;
    case 'replaced':
      // Not "replaced on": the end may be the line's own, with the replacement later.
      if (to === undefined && unread) {
        // Not "no date says": a date may well say, in a line this briefing did not read.
        return `A line replaces it. That line was not read here, so the briefing cannot say from which day; until then this line may still apply. ${noted}`;
      }
      return to === undefined
        ? `A line replaces it, and no date says from when. That line is not among the changes listed here. ${noted}`
        : `It stopped applying on ${to}, and a line replaces it. That line is not among the changes listed here. ${noted}`;
  }
}

/** When a line applies, as words: its effective range, or that it has none. */
export function appliesText(line: Pick<ObsLine, 'valid'>): string {
  const { valid } = line;
  if (!valid) return 'no date says';
  return valid.to ? `from ${valid.from} until ${valid.to}` : `from ${valid.from}`;
}

/** The latest day a change names inside the window, to order changes newest first. */
export function changeDay(line: Timed, window: Window): string {
  const days = [line.written, line.valid?.from, line.valid?.to].flatMap((date) =>
    date !== undefined && place(date, window) === 'within' ? [daysOf(date)?.last ?? date] : [],
  );
  return days.sort().pop() ?? '';
}
