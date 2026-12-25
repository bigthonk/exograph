// The two routes of Activity as feeds: pages in, records and what they cover out. The
// caller fetches the pages (`fetchTracePage` in `live`, `activityPages` in `../data`).

import type { TracePage } from '../../live/trace';
import type { Activity, ActivityWrite } from '../data';
import type { Gap, Span, Unread } from './types';
import type { LiveEvent } from '../../live/types';

/**
 * The pages of GET /api/trace, newest first, as far as they were read. The server keeps
 * at most a day of calls and prunes the rest without saying so, so the feed covers the
 * time from the oldest call it holds. Without any call, nothing is known.
 * `readAt` is when the first page was asked for.
 */
export function callsFrom(pages: readonly TracePage[], readAt: string): Span<LiveEvent> | Unread {
  const calls = new Map<number, LiveEvent>();
  // A page of another file is of other calls, whose numbers start again.
  const reset = pages.findLastIndex((page) => page.reset === true);
  for (const page of pages.slice(Math.max(reset, 0))) {
    for (const call of page.events) calls.set(call.seq, call);
  }
  const records = [...calls.values()].sort((a, b) => a.seq - b.seq);
  const oldest = records[0];
  if (!oldest) return { state: 'unread', why: pages.length > 0 ? 'empty' : 'not-asked' };
  const gaps: Gap[] = pages.at(-1)?.older === undefined ? [] : ['more'];
  return { state: 'read', records, since: oldest.t, until: readAt, gaps };
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * The pages of GET /api/activity asked with `since` and `until`, and no other filter:
 * RFC 3339 times, or days, which the route reads in UTC from their start and to their end.
 * Without an `until` in the query, give the time the first page was asked for.
 */
export function writesFrom(
  pages: readonly Activity[],
  asked: { since: string; until: string },
): Span<ActivityWrite> | Unread {
  const last = pages.at(-1);
  if (!last) return { state: 'unread', why: 'not-asked' };
  const writes = new Map<string, ActivityWrite>();
  for (const page of pages) {
    for (const write of page.writes) writes.set(`${write.vault}\u0000${write.write_id}`, write);
  }
  const gaps: Gap[] = [];
  if (last.more) gaps.push('more');
  if (pages.some((page) => page.cut)) gaps.push('cut');
  const since = DAY.test(asked.since) ? `${asked.since}T00:00:00Z` : asked.since;
  const until = DAY.test(asked.until) ? `${asked.until}T23:59:59.999Z` : asked.until;
  return { state: 'read', records: [...writes.values()], since, until, gaps };
}
