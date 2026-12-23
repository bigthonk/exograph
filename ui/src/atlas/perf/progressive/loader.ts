// The prototype's loader (issue 423): the same GET /api/graph answers as the production
// store (../../data.ts), handed on page by page. With the stable layout every note of a
// page already has its place, so a vault is shown from its first page instead of after
// its last, and a listing made again (after a write, or because the vault changed under
// it) is merged into what is shown instead of replacing it.
//
// It keeps production's limits: at most MEMORY_CAP notes in memory, at most
// MAX_IN_FLIGHT requests in flight, one listing a vault, and it never asks for a vault
// the session does not read. A listing the server
// ends with `cursor_expired` starts again from its first page, as the contract asks,
// but what was shown stays; after MAX_RESTARTS the vault says its notes may be out of
// date rather than failing.
//
// Looking for changes costs one request while nothing has changed: the overview only
// counts notes, so a line added to a note would go unseen by it. Instead the loader
// keeps the cursor of each listing it has shown and asks again with the oldest; the
// server refuses a cursor once any readable note has changed. While it still answers,
// only a vault listed before that cursor was issued is listed again (it may have
// changed in between); once it is refused, every vault held is. A vault revision in the
// overview would say the same for less (README.md).

import { ApiError, MAX_RETRY_AFTER } from '../../../api/client';
import { MAX_IN_FLIGHT, MEMORY_CAP, type GraphSource } from '../../data';
import type { Graph, GraphEdge, GraphFolder, GraphNote, GraphQuery } from '../../types';
import type { FolderCount } from './stable-layout';

/** Listings started again for one vault before it settles for what it has. */
export const MAX_RESTARTS = 8;
/**
 * The same for a listing made behind notes that are shown: nobody is waiting for it, so
 * it gives way sooner and the next look for changes tries again.
 */
export const REFRESH_RESTARTS = 1;

export interface ProgressiveVault {
  status: 'loading' | 'ready' | 'error';
  /** Every top folder of the vault with its count, from a listing's first page. */
  folderIndex: readonly FolderCount[] | null;
  folders: readonly GraphFolder[];
  sources: ReadonlyArray<{ path: string; title: string }>;
  edges: readonly GraphEdge[];
  /** Notes shown. */
  loaded: number;
  /** Notes in the vault. */
  total: number;
  /** Pages of the listing under way, or of the last one, received. */
  pages: number;
  /** Loading stopped at the memory cap: the rest are not shown. */
  partial: boolean;
  /** The server cut an answer at its size limit: some notes are missing. */
  cut: boolean;
  /** Times the listing started again because the vault changed under it. */
  restarts: number;
  /** A later listing is being merged into the notes shown. */
  refreshing: boolean;
  /** The last listing never got through whole: some notes shown may be out of date. */
  stale: boolean;
  error: ApiError | null;
}

export interface ProgressiveOverview {
  vaults: ReadonlyArray<{ id: string; notes: number }>;
  reefs: readonly string[];
  cut: boolean;
}

export interface ProgressiveSnapshot {
  status: 'loading' | 'ready' | 'error';
  overview: ProgressiveOverview | null;
  error: ApiError | null;
  vaults: ReadonlyMap<string, ProgressiveVault>;
  /** Notes in memory. */
  held: number;
  /**
   * The server asked to be left alone until this moment (ms since the epoch), and no
   * request has gone out since; null otherwise. Every request waits until then.
   */
  waitUntil: number | null;
}

function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

/** Waits `ms`; rejects as aborted when `signal` is. */
function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((done, fail) => {
    const aborted = () => {
      clearTimeout(timer);
      fail(new DOMException('Aborted', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', aborted);
      done();
    }, ms);
    if (signal.aborted) aborted();
    else signal.addEventListener('abort', aborted, { once: true });
  });
}

const byPath = <T extends { path: string }>(a: T, b: T) =>
  a.path < b.path ? -1 : a.path > b.path ? 1 : 0;

function edgeKey(edge: GraphEdge): string {
  return JSON.stringify([edge.kind, edge.name ?? '', edge.from, edge.to]);
}

/** The notes of one vault as they are shown: by top folder, then by path. */
class Shown {
  readonly folders = new Map<string, Map<string, GraphNote>>();
  readonly edges = new Map<string, GraphEdge>();
  count = 0;

  /** Adds or renews the notes of a page, up to `room` new ones. Returns how many it left out. */
  merge(page: readonly GraphFolder[], edges: readonly GraphEdge[], room: number): number {
    let dropped = 0;
    for (const folder of page) {
      let notes = this.folders.get(folder.path);
      for (const note of folder.notes) {
        if (!notes?.has(note.path)) {
          if (room <= 0) {
            dropped += 1;
            continue;
          }
          room -= 1;
          this.count += 1;
        }
        if (!notes) {
          notes = new Map();
          this.folders.set(folder.path, notes);
        }
        notes.set(note.path, note);
      }
    }
    for (const edge of edges) this.edges.set(edgeKey(edge), edge);
    return dropped;
  }

  list(): GraphFolder[] {
    return [...this.folders]
      .map(([path, notes]) => ({ path, notes: [...notes.values()].sort(byPath) }))
      .sort(byPath);
  }
}

export class ProgressiveStore {
  private snapshot: ProgressiveSnapshot = {
    status: 'loading',
    overview: null,
    error: null,
    vaults: new Map(),
    held: 0,
    waitUntil: null,
  };
  private readonly listeners = new Set<() => void>();
  private controller = new AbortController();
  private readonly readable: ReadonlySet<string>;
  /** What each vault shows; the snapshot's folders are made from it. */
  private readonly shown = new Map<string, Shown>();
  /** Each vault's latest listing: pages of an older one are dropped. */
  private readonly listings = new Map<string, number>();
  /** Vaults by last use, most recent last, for making room. */
  private readonly recent: string[] = [];
  /**
   * When each held vault's last whole listing was made, on this store's own clock: when
   * its first page was asked for, and, if that page gave a cursor, the cursor and when
   * it arrived.
   */
  private readonly listed = new Map<string, { asked: number; cursor?: string; issued?: number }>();
  /** Counts the store's requests and answers, to order them. */
  private clock = 0;
  /** Until when the server asked not to be asked again (`Retry-After` of a 429 or 503). */
  private holdUntil = 0;
  /** A look for changes is under way. */
  private looking = false;
  /** The person asked for a look while one was under way: it follows. */
  private asked = false;
  private readonly cap: number;
  private inFlight = 0;
  /** Requests waiting for one in flight to end, oldest first. */
  private readonly waiting: Array<() => void> = [];

  constructor(
    private readonly source: GraphSource,
    readable: readonly string[],
    options: { cap?: number } = {},
  ) {
    this.readable = new Set(readable);
    this.cap = options.cap ?? MEMORY_CAP;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): ProgressiveSnapshot => this.snapshot;

  /**
   * Stops every request in flight. A listing cut short is forgotten, so the store can
   * load again afterwards: a vault that was being listed for the first time is listed
   * afresh when it is next focused.
   */
  dispose() {
    this.controller.abort();
    const vaults = new Map(this.snapshot.vaults);
    for (const [id, state] of vaults) {
      this.listings.set(id, (this.listings.get(id) ?? 0) + 1);
      if (state.status === 'loading') {
        vaults.delete(id);
        this.shown.delete(id);
        this.listed.delete(id);
      } else if (state.refreshing) {
        vaults.set(id, { ...state, refreshing: false });
      }
    }
    this.set({ vaults });
  }

  private signal(): AbortSignal {
    if (this.controller.signal.aborted) this.controller = new AbortController();
    return this.controller.signal;
  }

  /** One GET /api/graph, never more than MAX_IN_FLIGHT at once (design spec 8.1). */
  private async ask(query: GraphQuery): Promise<Graph> {
    const signal = this.signal();
    if (this.inFlight >= MAX_IN_FLIGHT) {
      // The request that ends hands its place on.
      await new Promise<void>((go) => this.waiting.push(go));
      if (signal.aborted) {
        this.release();
        throw new DOMException('Aborted', 'AbortError');
      }
    } else {
      this.inFlight += 1;
    }
    try {
      // While the server asked to be left alone, every request waits, as in the
      // production store: one just made, and one that was queued for its turn when the
      // server asked. It waits with its turn taken, so those behind it wait too.
      for (let wait = this.holdUntil - Date.now(); wait > 0; wait = this.holdUntil - Date.now()) {
        await pause(wait, signal);
      }
      // The wait is over with the first request that goes out after it.
      if (this.snapshot.waitUntil !== null) this.set({ waitUntil: null });
      return await this.source.graph(query, { signal });
    } catch (error) {
      if (
        error instanceof ApiError &&
        (error.status === 429 || error.status === 503) &&
        error.retryAfter !== undefined
      ) {
        // As the production store does: the server said when to ask again.
        const wait = Math.min(error.retryAfter, MAX_RETRY_AFTER) * 1000;
        this.holdUntil = Math.max(this.holdUntil, Date.now() + wait);
        // Said on the page: until then a look the person asks for only waits.
        this.set({ waitUntil: this.holdUntil });
      }
      throw error;
    } finally {
      this.release();
    }
  }

  private release() {
    const next = this.waiting.shift();
    if (next) next();
    else this.inFlight -= 1;
  }

  private set(patch: Partial<ProgressiveSnapshot>) {
    const next = { ...this.snapshot, ...patch };
    let held = 0;
    for (const vault of next.vaults.values()) held += vault.loaded;
    next.held = held;
    this.snapshot = next;
    for (const listener of this.listeners) listener();
  }

  private put(id: string, state: ProgressiveVault) {
    const vaults = new Map(this.snapshot.vaults);
    vaults.set(id, state);
    this.set({ vaults });
  }

  /** Loads the overview: every readable vault with its count. The map shown stays on a failure. */
  async load(): Promise<boolean> {
    try {
      const graph = await this.ask({});
      this.set({
        status: 'ready',
        error: null,
        overview: {
          // Only vaults the session reads, even if an answer named another (spec 8.1).
          vaults: graph.vaults
            .filter((v) => this.readable.has(v.id))
            .map((v) => ({ id: v.id, notes: v.notes })),
          reefs: graph.reefs.map((r) => r.repo),
          cut: graph.cut === true,
        },
      });
      return true;
    } catch (error) {
      if (isAbort(error)) return false;
      this.set({ status: this.snapshot.overview ? 'ready' : 'error', error: toApiError(error) });
      return false;
    }
  }

  /** Makes sure a vault's notes are listed (it was focused). */
  focus(id: string) {
    if (!this.snapshot.overview?.vaults.some((v) => v.id === id)) return;
    this.touch(id);
    const existing = this.snapshot.vaults.get(id);
    if (existing && existing.status !== 'error') return;
    void this.list(id);
  }

  /**
   * Looks for changes, and lists again behind the notes shown each held vault that may
   * have changed: all of them with `all`, or when a readable note has changed since the
   * oldest listing that left a cursor; otherwise those listed before it, and any that
   * kept changing while it was listed. Without `all`, a vault whose listing failed is
   * left as it is.
   *
   * Without `all` (the timer) a look is skipped while another is under way or the
   * server asked to be left alone. With `all` (the person) it is never dropped: it
   * follows the look under way, and its requests wait out what the server asked.
   */
  async refresh(all = false): Promise<void> {
    if (this.looking) {
      // Not twice at once: a look that takes longer than the timer's step is not
      // followed by another on its heels, unless the person asked.
      if (all) this.asked = true;
      return;
    }
    if (!all && Date.now() < this.holdUntil) return;
    this.looking = true;
    // Taken once: `signal()` gives a new one after a dispose, which would never be aborted.
    const signal = this.signal();
    try {
      await this.look(all);
      // Not after a dispose: it stops every request, a look still to come too.
      while (this.asked && !signal.aborted) {
        this.asked = false;
        await this.look(true);
      }
    } finally {
      this.looking = false;
      this.asked = false;
    }
  }

  private async look(all: boolean): Promise<void> {
    const held = () =>
      [...this.snapshot.vaults]
        .filter(([, state]) => state.status !== 'loading' && !state.refreshing)
        .map(([id]) => id);
    // A vault whose listing failed waits for the person, as in production: `focus`, or
    // a look asked for with `all`. The timer's look does not try it again, and does
    // not ask with its cursor either: that cursor is from its last whole listing,
    // older than the failure, so once anything is written it would be refused at
    // every look.
    // Failed: with nothing to show, or part-way with what it had kept.
    const failed = (id: string) => {
      const state = this.snapshot.vaults.get(id);
      return state?.status === 'error' || (state !== undefined && state.error !== null);
    };
    const looked = all ? 'changed' : await this.unchangedSince(held().filter((id) => !failed(id)));
    // The question itself failed: nothing more is asked, and what is shown stays.
    if (looked === 'failed') return;
    if (looked === 'changed') {
      if (!(await this.load())) return;
      await Promise.all(
        held()
          .filter((id) => all || !failed(id))
          .map((id) => this.list(id)),
      );
      return;
    }
    // The server answers and nothing has changed: a failed look's error is over.
    if (this.snapshot.error) this.set({ error: null });
    const again = held().filter((id) => {
      const state = this.snapshot.vaults.get(id);
      const made = this.listed.get(id);
      // A listing is as old as its cursor, or with no cursor as its question.
      const from = made?.issued ?? made?.asked;
      if (failed(id)) return false;
      // Listed before the cursor that vouches, or one that kept changing: tried again.
      return from === undefined || from < looked.since || state?.stale === true;
    });
    if (again.length === 0) return;
    // A vault listed again may have a new count: the overview is read with it.
    if (!(await this.load())) return;
    await Promise.all(again.map((id) => this.list(id)));
  }

  /**
   * Whether a readable note has changed, in one request: the oldest cursor kept is asked
   * again, and the server answers it only while nothing has changed since it was issued.
   * `since` is that moment on the store's clock: a listing made after it is still good.
   * With no cursor kept (every vault held fits a page) it cannot be known, which counts
   * as changed. A question that fails for another reason says nothing, and is shown.
   */
  private async unchangedSince(
    ids: readonly string[],
  ): Promise<{ since: number } | 'changed' | 'failed'> {
    let oldest: { id: string; cursor: string; issued: number } | null = null;
    for (const id of ids) {
      const made = this.listed.get(id);
      if (made?.cursor === undefined || made.issued === undefined) continue;
      if (!oldest || made.issued < oldest.issued) {
        oldest = { id, cursor: made.cursor, issued: made.issued };
      }
    }
    if (!oldest) return 'changed';
    try {
      await this.ask({ vault: oldest.id, cursor: oldest.cursor });
      return { since: oldest.issued };
    } catch (error) {
      if (isAbort(error)) return 'failed';
      if (error instanceof ApiError && error.code === 'cursor_expired') return 'changed';
      this.set({ error: toApiError(error) });
      return 'failed';
    }
  }

  private touch(id: string) {
    const at = this.recent.indexOf(id);
    if (at >= 0) this.recent.splice(at, 1);
    this.recent.push(id);
  }

  private othersHeld(id: string): number {
    let n = 0;
    for (const [other, state] of this.snapshot.vaults) if (other !== id) n += state.loaded;
    return n;
  }

  /** Drops the least recently used other vaults until `needed` notes fit under the cap. */
  private makeRoom(id: string, needed: number) {
    let held = this.othersHeld(id);
    if (held + needed <= this.cap) return;
    const vaults = new Map(this.snapshot.vaults);
    for (const other of [...this.recent]) {
      if (held + needed <= this.cap) break;
      if (other === id) continue;
      const state = vaults.get(other);
      if (!state) continue;
      held -= state.loaded;
      vaults.delete(other);
      this.shown.delete(other);
      this.listed.delete(other);
      // Its listing, if still running, stops here: its pages are dropped.
      this.listings.set(other, (this.listings.get(other) ?? 0) + 1);
      this.recent.splice(this.recent.indexOf(other), 1);
    }
    this.set({ vaults });
  }

  private async list(id: string): Promise<void> {
    const listing = (this.listings.get(id) ?? 0) + 1;
    this.listings.set(id, listing);
    const stale = () => this.listings.get(id) !== listing;
    const total = this.snapshot.overview?.vaults.find((v) => v.id === id)?.notes ?? 0;
    this.makeRoom(id, Math.min(total, this.cap));
    const previous = this.snapshot.vaults.get(id);
    const hadNotes = previous !== undefined && previous.loaded > 0;
    let shown = this.shown.get(id);
    if (!shown || !hadNotes) {
      shown = new Shown();
      this.shown.set(id, shown);
    }
    // What this pass has listed: when it gets through whole it replaces what is shown,
    // so a note that is gone leaves the map.
    let pass = new Shown();
    let state: ProgressiveVault = {
      status: hadNotes ? previous.status : 'loading',
      folderIndex: previous?.folderIndex ?? null,
      folders: hadNotes ? previous.folders : [],
      sources: previous?.sources ?? [],
      edges: hadNotes ? previous.edges : [],
      loaded: hadNotes ? previous.loaded : 0,
      total: previous?.total ?? total,
      pages: 0,
      partial: previous?.partial ?? false,
      cut: false,
      restarts: 0,
      refreshing: hadNotes,
      stale: previous?.stale ?? false,
      error: null,
    };
    this.put(id, state);
    let cursor: string | undefined;
    // When this pass's first page was asked for, and the cursor it gave: kept when the
    // pass gets through, to ask later whether anything has changed since.
    let made: { asked: number; cursor?: string; issued?: number } = { asked: 0 };
    let pages = 0;
    let restarts = 0;
    let cut = false;
    let over = false;
    try {
      for (;;) {
        const query: GraphQuery = { vault: id };
        if (cursor !== undefined) query.cursor = cursor;
        else made = { asked: (this.clock += 1) };
        let page: Graph;
        try {
          page = await this.ask(query);
        } catch (error) {
          if (toApiError(error).code !== 'cursor_expired') throw error;
          if (stale()) return;
          if (restarts >= (hadNotes ? REFRESH_RESTARTS : MAX_RESTARTS)) {
            // The vault keeps changing: settle for the notes shown, and say so.
            state = { ...state, status: 'ready', refreshing: false, stale: true, restarts };
            this.put(id, state);
            return;
          }
          restarts += 1;
          pass = new Shown();
          cursor = undefined;
          pages = 0;
          cut = false;
          over = false;
          state = { ...state, restarts, pages: 0 };
          this.put(id, state);
          continue;
        }
        if (stale()) return;
        if (cursor === undefined && page.cursor !== undefined) {
          made = { ...made, cursor: page.cursor, issued: (this.clock += 1) };
        }
        pages += 1;
        const vault = page.vaults.find((v) => v.id === id);
        if (page.cut) cut = true;
        const folders = vault?.folders ?? [];
        // Never more than the cap in memory, counting the other vaults held.
        const room = Math.max(0, this.cap - this.othersHeld(id));
        if (pass.merge(folders, page.edges, room - pass.count) > 0) over = true;
        shown.merge(folders, page.edges, room - shown.count);
        const partial = over || (page.more && pass.count >= room);
        const done = !page.more || partial || page.cursor === undefined;
        if (done) {
          shown = pass;
          this.shown.set(id, shown);
          this.listed.set(id, made);
        }
        state = {
          ...state,
          status: done ? 'ready' : state.status,
          folders: shown.list(),
          edges: [...shown.edges.values()],
          loaded: shown.count,
          total: vault?.notes ?? state.total,
          pages,
          partial: done ? partial : state.partial,
          cut,
          refreshing: done ? false : state.refreshing,
          stale: done ? false : state.stale,
          restarts,
        };
        // Sources and the folder index come on a listing's first page.
        if (cursor === undefined && vault?.sources) state.sources = vault.sources;
        if (cursor === undefined && vault?.folder_index) {
          state.folderIndex = vault.folder_index.map(({ path, notes }) => ({ path, notes }));
        }
        this.put(id, state);
        if (done) return;
        cursor = page.cursor;
      }
    } catch (error) {
      if (isAbort(error) || stale()) return;
      // What is shown stays; the failure is named beside it.
      this.put(id, {
        ...state,
        status: state.loaded > 0 ? 'ready' : 'error',
        refreshing: false,
        stale: state.loaded > 0,
        error: toApiError(error),
      });
    }
  }
}
