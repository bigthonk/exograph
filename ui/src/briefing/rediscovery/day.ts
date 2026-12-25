// Days for the rediscovery card: how far apart two are, whether one is the anniversary of
// another, and which day it is where the reader is. Pure, except `useLocalDay`.
//
// Days are `YYYY-MM-DD`, compared and subtracted as calendar days, so neither a clock
// change nor the reader's time zone moves the distance between two of them.

import { useSyncExternalStore } from 'react';

import { today } from '../../provenance';
import { daysOf, isDay } from '../time';

/** Days from `from` until `to`; negative when `to` is earlier. Both must be days. */
export function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

export interface Anniversary {
  /** Whole years since the original day: 1 or more. */
  years: number;
  /** The original day is 29 February, and this year has none: it is kept on the 28th. */
  leap: boolean;
}

/**
 * Whether `day` is the day of the year of `original`, in a later year. A 29 February is
 * kept on 29 February in a leap year and on 28 February in any other, so it comes up once
 * a year like every other day. A date that is no whole day (`2026-03`) has no anniversary.
 */
export function anniversary(original: string, day: string): Anniversary | undefined {
  if (!isDay(original) || !isDay(day)) return undefined;
  const years = Number(day.slice(0, 4)) - Number(original.slice(0, 4));
  if (years < 1) return undefined;
  const [was, is] = [original.slice(5), day.slice(5)];
  if (was === is) return { years, leap: false };
  return was === '02-29' && is === '02-28' && !isDay(`${day.slice(0, 4)}-02-29`)
    ? { years, leap: true }
    : undefined;
}

const count = (n: number, unit: string) => `${String(n)} ${unit}${n === 1 ? '' : 's'}`;

/**
 * How long before `day` a date of a note line was: "1 year ago", "7 months ago", "45 days
 * ago", in whole units, never rounded up. A month or a year is counted from its last day,
 * so it is "at least" that long.
 */
export function agoText(date: string, day: string): string {
  const last = daysOf(date)?.last;
  if (last === undefined) return '';
  const [y = 0, m = 0, d = 0] = last.split('-').map(Number);
  const [ty = 0, tm = 0, td = 0] = day.split('-').map(Number);
  // 29 February is a whole year old on 28 February of a year without a 29th.
  const whole = td >= d || anniversary(last, day) !== undefined;
  const months = (ty - y) * 12 + (tm - m) - (whole ? 0 : 1);
  const text =
    months >= 12
      ? count(Math.floor(months / 12), 'year')
      : months >= 2
        ? count(months, 'month')
        : count(daysBetween(last, day), 'day');
  return `${isDay(date) ? '' : 'at least '}${text} ago`;
}

/** The longest an open page goes without looking at the clock again. */
const LOOK_EVERY = 5 * 60_000;

/**
 * Calls `changed` when it may be another day: at the reader's next midnight, at least
 * every five minutes (a new time zone, or a clock set by hand, announces itself nowhere),
 * and whenever the page is shown again. Each look finds the next midnight anew: that of
 * the time zone the reader is in by then.
 */
function watchClock(changed: () => void): () => void {
  let timer = 0;
  const arm = () => {
    window.clearTimeout(timer);
    const now = new Date();
    const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1).getTime();
    const wait = Math.min(Math.max(midnight - now.getTime(), 1), LOOK_EVERY);
    timer = window.setTimeout(look, wait);
  };
  const look = () => {
    changed();
    arm();
  };
  arm();
  document.addEventListener('visibilitychange', look);
  return () => {
    window.clearTimeout(timer);
    document.removeEventListener('visibilitychange', look);
  };
}

/** Today where the reader is, while the page is open: it moves on at midnight. */
export function useLocalDay(): string {
  return useSyncExternalStore(watchClock, () => today());
}
