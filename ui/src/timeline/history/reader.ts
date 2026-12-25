// Loads a history: what to list or read, how many frames that leaves requests for, and
// what may be kept from the load before.

import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { today as localToday } from '../../provenance';
import { isDay } from '../model';
import { dayBefore, daysWithin, sampleDays, skippedBefore } from './days';
import { effectiveOf } from './effective';
import { buildFrame, noneOf, type PartHistory } from './frame';
import { knowledgeOf, readCorpus, readsAll, type Corpus } from './knowledge';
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
import { Requests, type Rest } from './requests';
import type { Gap, GraphHistory, HistoryRequest } from './types';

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

/** What the last load of each reading of time read, for the next one. */
interface Held {
  /** Whole answers as of a day, by vault and day. */
  days: ReadonlyMap<string, Listing>;
  /**
   * Every note of the scope, by vault; null when one was not read to its end. A listing does
   * not tell the versions of a note apart, so notes of two loads are never put together.
   */
  corpora: ReadonlyMap<string, Corpus> | null;
}

/** What the reader keeps, if nothing changed under it. */
interface Kept extends Held {
  since: number;
  /** The scope and its listings, as text: when they are not the same, the rest is stale. */
  print: string;
}

/** One vault of a load, with its listing at the start. */
interface Loading {
  part: Part;
  now: Listed;
}

/**
 * Reads histories for one viewer. Make one for each session, and `dispose` of it when the
 * session ends: what it keeps is its own, so no other viewer is ever answered from it.
 */
export class HistoryReader {
  private kept: Kept | null = null;
  /** How often it was told to forget: a load under way then keeps nothing. */
  private forgotten = 0;
  private readonly readable: ReadonlySet<string>;
  private readonly today: () => string;
  private current: AbortController | null = null;
  private readonly rest: Rest = { until: 0 };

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
    this.current?.abort();
    const parts = partsOf(request);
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
    this.kept = null;
    this.forgotten += 1;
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
    const requests = new Requests(maxRequests, signal, this.rest);
    const today = this.today();
    const { forgotten } = this;

    const share = Math.floor(maxRequests / (LEAST_LISTINGS * parts.length));
    const maxNotes = Math.min(MAX_NOTES, Math.max(1, share) * PAGE_NOTES);
    const loading = await Promise.all(
      parts.map(async (part): Promise<Loading> => {
        const now: Listed = this.readable.has(part.vault)
          ? await listPart(this.source, requests, part, null, maxNotes)
          : { none: 'access' };
        return { part, now };
      }),
    );
    const print = printOf(loading);
    const kept = this.keptFor(print);
    const { days, histories, held } =
      time === 'knowledge'
        ? await this.knowledge(loading, kept, requests, { from, to, today, maxFrames })
        : await this.effective(loading, kept, requests, { from, to, maxFrames });
    signal.throwIfAborted();
    if (this.forgotten === forgotten) {
      const steady = print !== null && histories.every((h) => h.steady);
      this.kept = steady ? { since: kept?.since ?? Date.now(), print, ...held } : null;
    }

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
          this.readable,
        ),
      ),
      places: placesOf(open, request.world),
      changes: {
        days: changes.length,
        known: histories.every((h) => h.changesKnown) && (time === 'effective' || to <= today),
      },
      requests: { sent: requests.sent, max: maxRequests },
      ...(requests.retryAfter === undefined ? {} : { retryAfter: requests.retryAfter }),
    };
  }

  private async knowledge(
    loading: readonly Loading[],
    kept: Held | null,
    requests: Requests,
    { from, to, today, maxFrames }: { from: string; to: string; today: string; maxFrames: number },
  ): Promise<Read> {
    const corpora = new Map<string, Corpus>();
    const histories = await Promise.all(
      loading.map(async ({ part, now }) => {
        if (!isListing(now)) return nothing(part, now.none, 'knowledge');
        const corpus =
          kept?.corpora?.get(part.vault) ?? (await readCorpus(this.source, requests, part, now));
        if (corpus.closed) return nothing(part, corpus.closed, 'knowledge');
        if (readsAll(now, corpus)) corpora.set(part.vault, corpus);
        return knowledgeOf(part, now, corpus, today);
      }),
    );
    const held: Held = {
      days: kept?.days ?? new Map(),
      corpora: corpora.size === loading.length ? corpora : null,
    };
    const changes = histories.flatMap((h) => h.changes);
    const days =
      to > today
        ? knownDays(from, to, today, changes, maxFrames)
        : sampleDays(from, to, changes, maxFrames);
    return { days, histories, held };
  }

  private async effective(
    loading: readonly Loading[],
    kept: Held | null,
    requests: Requests,
    { from, to, maxFrames }: { from: string; to: string; maxFrames: number },
  ): Promise<Read> {
    let answers: ReadonlyMap<string, Listed> = new Map();
    const closed = new Set<Part>();
    const scope = loading.map(({ part }) => part);
    for (;;) {
      const open = loading.flatMap(({ part, now }) =>
        isListing(now) && !closed.has(part) ? [{ part, now, before: undatedDay(now, from) }] : [],
      );
      // Once a vault closed on the way, only the ends of the range: they were asked for first,
      // whatever the vault held, and how far the requests go for other days would tell of
      // its days of change. The next load finds it closed from the start.
      const ticks = closed.size > 0 ? [] : open.flatMap(({ now }) => now.ticks);
      const missing = (days: readonly string[]) => {
        // Those that a comparison needs first, should the requests run out.
        const ends = [days.at(-1) ?? to, days[0] ?? to];
        const inOrder = open.map((o) =>
          [...new Set([...ends, o.before, ...days])].map((day) => ({ ...o, day })),
        );
        return Array.from({ length: days.length + 1 }, (_, i) => i)
          .flatMap((i) => inOrder.flatMap((all) => all[i] ?? []))
          .filter(({ part, day }) => !answers.has(dayKey(part, day)));
      };
      const costOf = (days: readonly string[]) =>
        missing(days).reduce((sum, { now }) => sum + now.pages, 0);
      // No more days than there are to show, or than could be asked for.
      let max = Math.min(maxFrames, new Set(ticks).size + 2, requests.left + 2);
      let days = sampleDays(from, to, ticks, max);
      // Fewer frames, each of them whole, rather than more with holes in them.
      while (max > 1 && costOf(days) > requests.left) {
        max -= 1;
        days = sampleDays(from, to, ticks, max);
      }
      // Days of one load only: an edit that leaves the listing as it was could otherwise show
      // as a change between a day that was kept and one asked for now.
      const { days: before } = kept ?? {};
      if (
        closed.size === 0 &&
        before &&
        missing(days).every(({ part, day }) => before.has(dayKey(part, day)))
      ) {
        answers = before;
      }
      const asked = new Map(answers);
      const closing = await Promise.all(
        missing(days).map(async ({ part, now, day }) => {
          // As far as the first listing went: past its end, a note would be new.
          const most = listsAll(now) ? Infinity : now.notes.length;
          const listed = await listPart(this.source, requests, part, day, most);
          asked.set(dayKey(part, day), listed);
          return !isListing(listed) && listed.none === 'access' ? [part] : [];
        }),
      );
      answers = asked;
      // A vault closed on the way. What was read of it goes, and the days are chosen again.
      if (closing.some((parts) => parts.length > 0)) {
        for (const part of closing.flat()) closed.add(part);
        continue;
      }
      const histories = loading.map(({ part, now }) => {
        if (!isListing(now)) return nothing(part, now.none, 'effective');
        if (closed.has(part)) return nothing(part, 'access', 'effective');
        const before = undatedDay(now, from);
        return effectiveOf(part, now, before, days, scope, (day) => asked.get(dayKey(part, day)));
      });
      const whole = [...answers].flatMap(([key, listed]) =>
        isListing(listed) && listsWhole(listed) ? [[key, listed] as const] : [],
      );
      return {
        days,
        histories,
        held: { days: new Map(whole), corpora: kept?.corpora ?? null },
      };
    }
  }

  /** What is kept, if the scope and all its listings are what it was read under. */
  private keptFor(print: string | null): Kept | null {
    if (!this.kept || this.kept.print !== print) return null;
    return Date.now() - this.kept.since < KEEP_MS ? this.kept : null;
  }
}

/** What a load read: the days to show, each vault's history, and what may be kept. */
interface Read {
  days: string[];
  histories: PartHistory[];
  held: Held;
}

const dayKey = (part: Part, day: string) => `${part.vault}\n${day}`;

/** Whether the server gave all that was asked of it. */
const listsWhole = (listed: Listing) => listed.gaps.every((gap) => gap === 'pages');

/**
 * The scope and its listings as text. Null when one is missing, or lacks links or dates: an
 * edit, or a vault that closed at the far end of a link, could then go unseen.
 */
function printOf(loading: readonly Loading[]): string | null {
  const whole = loading.every(({ now }) => isListing(now) && listsWhole(now));
  return whole ? JSON.stringify(loading) : null;
}

/** A vault that no frame says anything of. */
function nothing(part: Part, gap: Gap, time: HistoryRequest['time']): PartHistory {
  return {
    changes: [],
    changesKnown: false,
    closed: true,
    steady: false,
    frame: () => noneOf(part, gap, null, time),
  };
}

/** The day whose listing shows only links that no date put there. */
function undatedDay(now: Listing, from: string): string {
  const first = now.ticks[0];
  return first === undefined || from < first ? from : dayBefore(first);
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
