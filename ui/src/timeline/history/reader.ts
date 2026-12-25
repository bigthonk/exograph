// Loads a history: what to list or read, how many frames that leaves requests for, and
// what may be kept from the load before.

import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { today as localToday } from '../../provenance';
import { isDay } from '../model';
import { dayBefore, daysWithin, sampleDays, skippedBefore } from './days';
import { effectiveFrame, undatedOf } from './effective';
import { buildFrame, noneOf, type PartHistory } from './frame';
import { knowledgeOf, readCorpus, type NoteRecord } from './knowledge';
import {
  isListing,
  listPart,
  listsAll,
  type HistorySource,
  type Listed,
  type Listing,
  type Part,
} from './listing';
import { placesOf } from './places';
import { Requests } from './requests';
import type { GraphHistory, HistoryRequest } from './types';

export const DEFAULT_FRAMES = 24;
export const DEFAULT_REQUESTS = 120;
/** The most notes listed of one vault, as on the map (`MEMORY_CAP`). */
const MAX_NOTES = 2000;
/** Notes to a page of GET /api/graph. */
const PAGE_NOTES = 200;
/** An effective history needs four listings to compare two days: now, undated, and both. */
const LEAST_LISTINGS = 4;
/** How long answers are used again. An edit that changes no count can go unseen as long. */
const KEEP_MS = 60_000;

/** Who the reader reads for: a session, or the part of one that matters here. */
export type HistoryViewer = Pick<Session, 'vaults'>;

/** What is kept of one vault, or one folder, for as long as its listing stays the same. */
interface Kept {
  since: number;
  /** The listing at the start of the load, as text: another one makes the rest stale. */
  print: string;
  days: Map<string, Listing>;
  records: Map<string, NoteRecord>;
}

/** One vault of a load, once its listing at the start is in. */
interface Loading {
  part: Part;
  now: Listed;
  kept: Kept | null;
}

/**
 * Reads histories for one viewer. Make one for each session, and `dispose` of it when the
 * session ends: what it keeps is its own, so no other viewer is ever answered from it.
 */
export class HistoryReader {
  private readonly kept = new Map<string, Kept>();
  private readonly readable: ReadonlySet<string>;
  private readonly today: () => string;
  private current: AbortController | null = null;
  /** The server asked for time: no request before this (`Date.now()`). */
  private restUntil = 0;

  constructor(
    private readonly source: HistorySource,
    viewer: HistoryViewer,
    options: { today?: () => string } = {},
  ) {
    this.readable = new Set(viewer.vaults.read);
    this.today = options.today ?? localToday;
  }

  /**
   * Loads a history. A later `load` ends this one: its requests are cancelled and it
   * rejects with an `AbortError`, as it does when `signal` stops. It rejects with a
   * `RangeError` for a request that makes no sense, and with the `ApiError` of a 401.
   * Anything else that goes wrong is said in the frames.
   */
  async load(request: HistoryRequest, options: { signal?: AbortSignal } = {}) {
    const parts = partsOf(request);
    this.current?.abort();
    const controller = new AbortController();
    this.current = controller;
    const stop = () => {
      controller.abort();
    };
    if (options.signal?.aborted) stop();
    options.signal?.addEventListener('abort', stop, { once: true });
    try {
      return await this.run(request, parts, controller.signal);
    } catch (error) {
      if (error instanceof ApiError && error.unauthorized) this.forget();
      // The rest of a load that failed is not wanted either.
      controller.abort();
      throw error;
    } finally {
      options.signal?.removeEventListener('abort', stop);
    }
  }

  /** Drops what is kept: the memory changed, so the next load asks for all of it again. */
  forget() {
    this.kept.clear();
  }

  /** Ends the load under way and drops what is kept. */
  dispose() {
    this.current?.abort();
    this.forget();
  }

  private async run(
    request: HistoryRequest,
    parts: readonly Part[],
    signal: AbortSignal,
  ): Promise<GraphHistory> {
    const { from, to, time, maxFrames = DEFAULT_FRAMES, maxRequests = DEFAULT_REQUESTS } = request;
    const requests = new Requests(maxRequests, signal, (seconds) => {
      this.restUntil = Math.max(this.restUntil, Date.now() + seconds * 1000);
    });
    const rest = Math.ceil((this.restUntil - Date.now()) / 1000);
    if (rest > 0) requests.stop('busy', rest);
    const today = this.today();

    const share = Math.floor(maxRequests / (LEAST_LISTINGS * parts.length));
    const maxNotes = Math.min(MAX_NOTES, Math.max(1, share) * PAGE_NOTES);
    const loading = await Promise.all(
      parts.map(async (part): Promise<Loading> => {
        const now: Listed = this.readable.has(part.vault)
          ? await listPart(this.source, requests, part, null, maxNotes)
          : { none: 'access' };
        return { part, now, kept: this.keptFor(part, now) };
      }),
    );

    const plan = (changes: readonly string[], max: number) =>
      time === 'knowledge' && to > today
        ? knownDays(from, to, today, changes, max)
        : sampleDays(from, to, changes, max);
    let histories: PartHistory[];
    let days: string[];
    if (time === 'knowledge') {
      histories = await Promise.all(loading.map((l) => this.knowledge(l, requests, today)));
      days = plan(
        histories.flatMap((h) => h.changes),
        maxFrames,
      );
    } else {
      const ticks = loading.flatMap(({ now }) => (isListing(now) ? now.ticks : []));
      // No more days than there are to show, or than could be asked for or were kept.
      const kept = loading.reduce((n, l) => n + (l.kept?.days.size ?? 0), 0);
      let max = Math.min(maxFrames, new Set(ticks).size + 2, requests.left + kept + 2);
      days = plan(ticks, max);
      // Fewer frames, each of them whole, rather than more with holes in them.
      while (max > 1 && costOf(loading, days, from) > requests.left) {
        max -= 1;
        days = plan(ticks, max);
      }
      const asked = days;
      histories = await Promise.all(loading.map((l) => this.effective(l, asked, from, requests)));
      // The days of change of a vault that closed on the way are not told either.
      const told = new Set([from, to, ...histories.flatMap((h) => h.changes)]);
      days = days.filter((day) => told.has(day));
    }
    signal.throwIfAborted();

    const changes = daysWithin(
      histories.flatMap((h) => h.changes),
      from,
      time === 'knowledge' && to > today ? today : to,
    );
    const skipped = skippedBefore(days, changes);
    const open = loading.flatMap(({ part, now }, i) =>
      isListing(now) && histories[i]?.closed !== true ? [{ part, now }] : [],
    );
    return {
      time,
      frames: days.map((day, i) =>
        buildFrame(
          day,
          skipped[i] ?? 0,
          time,
          parts,
          histories.map((h) => h.frame(day)),
        ),
      ),
      places: placesOf(open, request.world),
      changes: { days: changes.length, known: histories.every((h) => h.changesKnown) },
      requests: { sent: requests.sent, max: maxRequests },
      ...(requests.retryAfter === undefined ? {} : { retryAfter: requests.retryAfter }),
    };
  }

  private async knowledge(
    { part, now, kept }: Loading,
    requests: Requests,
    today: string,
  ): Promise<PartHistory> {
    if (!isListing(now)) return this.nothing(part, now.none, 'knowledge');
    const corpus = await readCorpus(this.source, requests, part, now, kept?.records ?? new Map());
    if (corpus.closed) return this.nothing(part, corpus.closed, 'knowledge');
    for (const [path, record] of corpus.records) kept?.records.set(path, record);
    // What was kept of a note that changed is of a version that is gone.
    for (const path of corpus.unread.keys()) kept?.records.delete(path);
    return knowledgeOf(part, now, corpus, today);
  }

  private async effective(
    { part, now, kept }: Loading,
    days: readonly string[],
    from: string,
    requests: Requests,
  ): Promise<PartHistory> {
    if (!isListing(now)) return this.nothing(part, now.none, 'effective');
    const before = undatedDay(now, from);
    const wanted = [...new Set([before, days[0] ?? before, days.at(-1) ?? before, ...days])];
    const answers = new Map<string, Listed>();
    await Promise.all(
      wanted.map(async (day) => {
        const had = kept?.days.get(day);
        // As far as the first listing went: past its end, a note would be new.
        const most = listsAll(now) ? Infinity : now.notes.length;
        const listed = had ?? (await listPart(this.source, requests, part, day, most));
        answers.set(day, listed);
        const complete =
          isListing(listed) && listed.gaps.every((gap) => gap === 'cut' || gap === 'pages');
        if (complete) kept?.days.set(day, listed);
      }),
    );
    // The vault closed on the way: what was read before that is not shown either.
    if ([...answers.values()].some((a) => !isListing(a) && a.none === 'access')) {
      return this.nothing(part, 'access', 'effective');
    }
    const undated = undatedOf(answers.get(before));
    return {
      changes: now.ticks,
      changesKnown: !now.gaps.includes('cut'),
      frame: (day) => effectiveFrame(part, day, now, answers.get(day), undated),
    };
  }

  /** A vault that no frame says anything of. */
  private nothing(
    part: Part,
    gap: Parameters<typeof noneOf>[1],
    time: HistoryRequest['time'],
  ): PartHistory {
    if (gap === 'access') {
      for (const key of [...this.kept.keys()]) {
        if (key.startsWith(`${part.vault}\n`)) this.kept.delete(key);
      }
    }
    return {
      changes: [],
      changesKnown: false,
      closed: true,
      frame: () => noneOf(part, gap, null, time),
    };
  }

  /** What is kept for `part`, if its listing is still the one it was read under. */
  private keptFor(part: Part, now: Listed): Kept | null {
    const at = Date.now();
    for (const [key, kept] of this.kept) if (at - kept.since >= KEEP_MS) this.kept.delete(key);
    if (!isListing(now)) return null;
    const key = `${part.vault}\n${part.folder ?? ''}`;
    const print = JSON.stringify([now.total, now.gaps, now.ticks, now.notes, now.edges]);
    const had = this.kept.get(key);
    if (had?.print === print) return had;
    const kept: Kept = { since: at, print, days: new Map(), records: new Map() };
    this.kept.set(key, kept);
    return kept;
  }
}

/** The day whose listing shows only links that no date put there. */
function undatedDay(now: Listing, from: string): string {
  const first = now.ticks[0];
  return first === undefined || from < first ? from : dayBefore(first);
}

/** The requests that listing `days` of every vault still takes. */
function costOf(loading: readonly Loading[], days: readonly string[], from: string): number {
  let cost = 0;
  for (const { now, kept } of loading) {
    if (!isListing(now)) continue;
    const wanted = new Set([undatedDay(now, from), ...days]);
    for (const day of wanted) if (!kept?.days.has(day)) cost += now.pages;
  }
  return cost;
}

/** `sampleDays` up to today, and the end of the range, which has not come yet. */
function knownDays(
  from: string,
  to: string,
  today: string,
  changes: readonly string[],
  max: number,
): string[] {
  if (max <= 2 || today < from) return sampleDays(from, to, [], max);
  return [...sampleDays(from, today, changes, max - 1), to];
}

function partsOf({ scope, from, to, maxFrames, maxRequests }: HistoryRequest): Part[] {
  if (!isDay(from) || !isDay(to)) throw new RangeError('from and to are days: YYYY-MM-DD');
  if (from > to) throw new RangeError('from is after to');
  for (const max of [maxFrames ?? 1, maxRequests ?? 1]) {
    if (!Number.isSafeInteger(max) || max < 1) {
      throw new RangeError('maxFrames and maxRequests are whole numbers from 1');
    }
  }
  const vaults = [...new Set(scope.vaults)];
  if (vaults.length === 0) throw new RangeError('the scope names no vault');
  const folder = scope.folder?.replace(/^\/+|\/+$/g, '') ?? null;
  if (folder !== null && vaults.length > 1) throw new RangeError('a folder is of one vault');
  if (folder === '') throw new RangeError('the folder has no name');
  return vaults.map((vault) => ({ vault, folder }));
}
