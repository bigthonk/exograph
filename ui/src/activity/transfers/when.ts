// When something happened, as far as its record tells: a stretch of time that surely holds
// it. Two records are ordered only when their stretches do not overlap.

import { isNoteDate } from '../../provenance/model';

export interface When {
  /** Milliseconds since 1970, both inclusive. */
  from: number;
  to: number;
  /** For a stamp: the first and the last day it can mean. */
  days?: [string, string];
  /** For a recorded call: its session and its place in the trace. */
  call?: { session: string; seq: number };
}

const HOUR = 3_600_000;
// With its offset: a time without one means another moment on another machine.
const RFC3339 = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

const dayOf = (ms: number) => new Date(ms).toISOString().slice(0, 10);

/** A finished call: it ran from `ms` before `t` until `t`. */
export function whenOfCall(call: {
  t: string;
  ms: number;
  session: string;
  seq: number;
}): When | undefined {
  const to = Date.parse(call.t);
  if (Number.isNaN(to)) return undefined;
  return { from: to - call.ms, to, call: { session: call.session, seq: call.seq } };
}

/** A time of the write log, which is cut to the second. */
export function whenOfSecond(t: string): When | undefined {
  const from = Date.parse(t);
  return Number.isNaN(from) ? undefined : { from, to: from + 999 };
}

/**
 * The date in a line's stamp. It is the server's local date (contract 4.2) and the server's
 * time zone is not known, so the stretch reaches from the first place on earth where that
 * day starts to the last where it ends.
 */
export function whenOfStamp(date: string): When | undefined {
  if (!isNoteDate(date)) return undefined;
  const [year = 0, month, day] = date.split('-').map(Number);
  const start = Date.UTC(year, (month ?? 1) - 1, day ?? 1);
  const end =
    month === undefined
      ? Date.UTC(year + 1, 0, 1)
      : day === undefined
        ? Date.UTC(year, month, 1)
        : start + 24 * HOUR;
  return {
    from: start - 14 * HOUR,
    to: end + 12 * HOUR - 1,
    days: [dayOf(start), dayOf(end - 1)],
  };
}

/**
 * Whether `a` was surely over when `b` began. Within one millisecond only the trace can tell,
 * and only for two calls of one session, which one server records in the order it ran them.
 */
export function before(a: When | undefined, b: When | undefined): boolean {
  if (!a || !b) return false;
  if (a.to !== b.from) return a.to < b.from;
  return a.call !== undefined && a.call.session === b.call?.session && a.call.seq < b.call.seq;
}

/** Tells whether something is recorded as of a day or a time. Throws on any other text. */
export function cutoff(asOf: string | undefined): (when: When) => 'yes' | 'no' | 'unclear' {
  if (asOf === undefined) return () => 'yes';
  const day = DAY.test(asOf) ? asOf : undefined;
  const last = Date.parse(day === undefined ? asOf : `${day}T23:59:59.999Z`);
  const isTime = day !== undefined || RFC3339.test(asOf);
  // `Date.parse` takes 30 February for 2 March.
  if (!isTime || !isNoteDate(asOf.slice(0, 10)) || Number.isNaN(last)) {
    throw new RangeError(`asOf is neither a day nor a time: ${asOf}`);
  }
  return (when) => {
    // A stamp is a day, and a day is asked for: the two are compared as days.
    if (day !== undefined && when.days) {
      if (when.days[1] <= day) return 'yes';
      return when.days[0] > day ? 'no' : 'unclear';
    }
    if (when.to <= last) return 'yes';
    return when.from > last ? 'no' : 'unclear';
  };
}
