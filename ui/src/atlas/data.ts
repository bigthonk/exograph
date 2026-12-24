// Where the atlas gets its graph (design spec 8.1 "Loading the graph", section 12): the
// overview of readable vaults first, then a vault's notes when it is focused or zoomed,
// following `cursor` until `more` is false, at most 4 requests in flight and at most
// 2,000 notes in memory. A 429 or 503 that gives `Retry-After` holds back every
// request not yet sent until that wait has passed; the one refused is not tried again
// until the person asks (spec 9). The store is plain TypeScript, so it is tested
// without React.

import { useEffect, useMemo, useSyncExternalStore } from 'react';

import { ApiError, MAX_RETRY_AFTER, type ApiClient } from '../api/client';
import type { Graph, GraphEdge, GraphFolder, GraphQuery } from './types';
import { quietFailure } from '../live/changes';

/** Anything that answers GET /api/graph: the client, or invented data in the tests. */
export interface GraphSource {
  graph(query: GraphQuery, options?: { signal?: AbortSignal }): Promise<Graph>;
}

/** GET /api/graph through the typed client. */
export function sourceFor(api: Pick<ApiClient, 'get'>): GraphSource {
  return { graph: (query, options) => api.get('graph', query, options) };
}

/** Most notes the map holds (spec 12). A refresh's pages count once they are put in. */
export const MEMORY_CAP = 2000;
/** Most graph requests in flight (spec 8.1). */
export const MAX_IN_FLIGHT = 4;

export interface Overview {
  vaults: ReadonlyArray<{ id: string; notes: number }>;
  reefs: readonly string[];
  ticks: readonly string[];
  resolved: { input: string; date: string } | null;
  /** The server cut the overview at its size limit (spec 16). */
  cut: boolean;
}

/** A top folder of a whole vault and its count of notes, from the vault's first page. */
export interface FolderCount {
  path: string;
  notes: number;
}

export interface VaultState {
  status: 'loading' | 'ready' | 'error';
  /**
   * A new listing is in flight while the previous one stays visible. After a failure the
   * error stays too: the notes shown may be of another day (`asOf`).
   */
  refreshing?: boolean;
  folders: readonly GraphFolder[];
  /**
   * Every top folder of the vault with its count (`folder_index`), held or not, so a
   * vault past the memory cap can still name its folders; null until a server sends it.
   */
  folderIndex: readonly FolderCount[] | null;
  sources: ReadonlyArray<{ path: string; title: string }>;
  edges: readonly GraphEdge[];
  /** Notes received so far. */
  loaded: number;
  /** The notes in the vault, or in the folder asked for. */
  total: number;
  /** The folder the notes were limited to, for a vault too big to hold whole. */
  folder: string | null;
  /** The day the notes were listed on; null for now. */
  asOf: string | null;
  /** Loading stopped at the memory cap: the rest are not drawn. */
  partial: boolean;
  /** The server cut an answer at its size limit (spec 16): some notes are missing. */
  cut: boolean;
  error: ApiError | null;
  /** Something the person should know, such as a listing that restarted. */
  notice: string | null;
}

/** What the map draws of a vault, and the day it was listed at. */
export type DrawnVault = { id: string } & Pick<
  VaultState,
  'folders' | 'sources' | 'edges' | 'asOf'
>;

export interface AtlasSnapshot {
  status: 'loading' | 'ready' | 'error';
  overview: Overview | null;
  /** Why the latest overview failed; the last good map stays. */
  error: ApiError | null;
  /** The `as_of` of the map shown: the last one the server accepted. */
  asOf: string | null;
  /** An `as_of` on its way. */
  pendingAsOf: string | null | undefined;
  /** Why the server refused the `as_of` asked for. */
  asOfError: ApiError | null;
  vaults: ReadonlyMap<string, VaultState>;
  /**
   * The vaults whose notes are on the map. The same array until one joins, leaves or has
   * its listing put in anew, whatever else changes in `vaults`: the map is laid out again
   * when it changes.
   */
  drawn: readonly DrawnVault[];
  /** Notes in memory. */
  held: number;
  /** Notes in readable vaults not in memory, when the cap kept them out. */
  notDrawn: number;
}

function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

/** Resolves after `ms`, or rejects as an abort when `signal` stops first. */
function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(new DOMException('The atlas stopped loading.', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort);
      resolve();
    }, ms);
    if (signal.aborted) abort();
    else signal.addEventListener('abort', abort, { once: true });
  });
}

/** Runs at most `limit` tasks at once, in the order they were asked for. */
class Gate {
  private running = 0;
  private readonly waiting: Array<() => void> = [];
  peak = 0;
  constructor(private readonly limit: number) {}

  async run<T>(task: () => Promise<T>): Promise<T> {
    if (this.running >= this.limit) {
      // A finishing task hands its slot straight to the next in line, so no newcomer
      // can take it between the hand-over and the wake-up.
      await new Promise<void>((resolve) => this.waiting.push(resolve));
    } else {
      this.running += 1;
    }
    this.peak = Math.max(this.peak, this.running);
    try {
      return await task();
    } finally {
      const next = this.waiting.shift();
      if (next) next();
      else this.running -= 1;
    }
  }
}

function emptyVault(
  total: number,
  folder: string | null,
  asOf: string | null,
  folderIndex: readonly FolderCount[] | null = null,
): VaultState {
  return {
    status: 'loading',
    folders: [],
    folderIndex,
    sources: [],
    edges: [],
    loaded: 0,
    total,
    folder,
    asOf,
    partial: false,
    cut: false,
    error: null,
    notice: null,
  };
}

/** The first `room` notes of a page's folders, in order, and how many were left out. */
function keepUpTo(
  page: readonly GraphFolder[],
  room: number,
): { folders: GraphFolder[]; count: number; dropped: number } {
  const folders: GraphFolder[] = [];
  let count = 0;
  let dropped = 0;
  for (const folder of page) {
    const take = Math.max(0, Math.min(folder.notes.length, room - count));
    dropped += folder.notes.length - take;
    if (take > 0) {
      folders.push(
        take === folder.notes.length ? folder : { ...folder, notes: folder.notes.slice(0, take) },
      );
      count += take;
    }
  }
  return { folders, count, dropped };
}

function mergeFolders(into: Map<string, GraphFolder>, page: readonly GraphFolder[]) {
  for (const folder of page) {
    const had = into.get(folder.path);
    into.set(
      folder.path,
      had ? { path: folder.path, notes: [...had.notes, ...folder.notes] } : folder,
    );
  }
}

export class AtlasStore {
  private snapshot: AtlasSnapshot;
  private readonly listeners = new Set<() => void>();
  private readonly gate = new Gate(MAX_IN_FLIGHT);
  private controller = new AbortController();
  /** After a 429 or 503 with `Retry-After`: no request goes out before this (`Date.now()`). */
  private holdUntil = 0;
  /** When the wait of each 429 or 503 shown ends (`Date.now()`), from when it was shown. */
  private readonly deadlines = new WeakMap<ApiError, number>();
  /** Partial vaults being listed again now that there is room. */
  private readonly refilling = new Set<string>();
  /** The listing under way of each vault, and whether something newer has taken its place. */
  private readonly underWay = new Map<string, () => boolean>();
  /** Each vault's latest listing: pages of an older one are dropped. */
  private readonly listings = new Map<string, number>();
  private readonly readable: ReadonlySet<string>;
  /** Bumped by each as_of change: answers for an older one are dropped. */
  private generation = 0;
  /**
   * Every date of the lines in reach, from the overview at Now. At a past date the
   * server's ticks are only those of lines valid then, so the scrubber keeps these and
   * can still step one tick either way (spec 6, 8.1).
   */
  private allTicks: readonly string[] | null = null;
  private askingTicks = false;
  /** A refresh is reading the overview: another one waits for the next change. */
  private refreshingOverview = false;
  /** Vaults a refresh is listing again, unseen: no state of theirs says so. */
  private readonly quietListings = new Set<string>();
  /** Vaults by last use, most recent last, for making room. */
  private readonly recent: string[] = [];
  /** Vaults dropped to stay under the cap. */
  private readonly evicted = new Set<string>();

  constructor(
    private readonly source: GraphSource,
    readable: readonly string[],
  ) {
    this.readable = new Set(readable);
    this.snapshot = {
      status: 'loading',
      overview: null,
      error: null,
      asOf: null,
      pendingAsOf: undefined,
      asOfError: null,
      vaults: new Map(),
      drawn: [],
      held: 0,
      notDrawn: 0,
    };
  }

  /** The most requests that were in flight at once. */
  get peakInFlight(): number {
    return this.gate.peak;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): AtlasSnapshot => this.snapshot;

  /**
   * Stops every request in flight. The store can load again afterwards: React's
   * Strict Mode unmounts and mounts the same store once in development.
   */
  dispose() {
    this.controller.abort();
  }

  private signal(): AbortSignal {
    if (this.controller.signal.aborted) this.controller = new AbortController();
    return this.controller.signal;
  }

  private set(patch: Partial<AtlasSnapshot>) {
    const next = { ...this.snapshot, ...patch };
    const vaults = next.vaults;
    let held = 0;
    for (const v of vaults.values()) held += v.loaded;
    const total = next.overview?.vaults.reduce((sum, v) => sum + v.notes, 0) ?? 0;
    const capped = [...vaults.values()].some((v) => v.partial) || this.evicted.size > 0;
    next.held = held;
    next.notDrawn = capped ? Math.max(0, total - held) : 0;
    const drawn = drawnOf(vaults);
    if (!sameDrawn(drawn, next.drawn)) next.drawn = drawn;
    this.snapshot = next;
    for (const listener of this.listeners) listener();
  }

  /** Asks for `query` once a slot is free and any wait has passed, unless `stale` by then. */
  private async fetch(query: GraphQuery, stale: () => boolean): Promise<Graph> {
    const signal = this.signal();
    return this.gate.run(async () => {
      // Looked at once the slot is ours, so a request already queued when the server
      // asked for time waits too; a later refusal can lengthen the wait. An answer no
      // longer wanted (another date, a vault dropped or listed again) is not asked for,
      // nor waited for: the slot goes to the next in line.
      for (;;) {
        if (stale()) throw new DOMException('The answer is no longer wanted.', 'AbortError');
        const wait = this.holdUntil - Date.now();
        if (wait <= 0) break;
        await sleep(wait, signal);
      }
      try {
        return await this.source.graph(query, { signal });
      } catch (error) {
        if (
          error instanceof ApiError &&
          (error.status === 429 || error.status === 503) &&
          error.retryAfter !== undefined
        ) {
          const wait = Math.min(error.retryAfter, MAX_RETRY_AFTER) * 1000;
          this.holdUntil = Math.max(this.holdUntil, Date.now() + wait);
          this.lengthenWaits();
        }
        throw error;
      }
    });
  }

  /**
   * A 429 or 503 as shown: waiting at least until the store's hold ends, so Try again is
   * never offered while the store would still hold the request back.
   */
  private held(error: ApiError): ApiError {
    if (error.status !== 429 && error.status !== 503) return error;
    const now = Date.now();
    // Its countdown runs from when it was first shown, so it ends at its deadline.
    const deadline = this.deadlines.get(error) ?? now + (error.retryAfter ?? 0) * 1000;
    this.deadlines.set(error, deadline);
    if (this.holdUntil <= deadline) return error;
    const left = Math.ceil((this.holdUntil - now) / 1000);
    const longer = new ApiError(
      error.status,
      error.code,
      error.message,
      error.body,
      error.field,
      left,
    );
    this.deadlines.set(longer, now + left * 1000);
    return longer;
  }

  /** After a refusal lengthened the hold: every 429 or 503 shown waits to its new end. */
  private lengthenWaits() {
    const error = this.snapshot.error && this.held(this.snapshot.error);
    const vaults = new Map(this.snapshot.vaults);
    let changed = error !== this.snapshot.error;
    for (const [id, state] of vaults) {
      if (!state.error) continue;
      const longer = this.held(state.error);
      if (longer === state.error) continue;
      vaults.set(id, { ...state, error: longer });
      changed = true;
    }
    if (changed) this.set({ error, vaults });
  }

  /**
   * Loads the overview: every readable vault with its count, the reefs and the ticks.
   * `keepError` keeps the message of a date just refused.
   */
  async load(asOf: string | null = this.snapshot.asOf, keepError = false): Promise<boolean> {
    const generation = ++this.generation;
    const previousListings = new Map(this.listings);
    this.set({
      pendingAsOf: asOf,
      ...(this.snapshot.overview ? {} : { status: 'loading' as const }),
    });
    try {
      const graph = await this.fetch(
        asOf === null ? {} : { as_of: asOf },
        () => generation !== this.generation,
      );
      if (generation !== this.generation) return false;
      if (asOf === null) this.allTicks = graph.ticks;
      const overview = this.overviewOf(graph);
      const reload = [...this.snapshot.vaults.entries()];
      this.set({
        status: 'ready',
        overview,
        error: null,
        asOf,
        pendingAsOf: undefined,
        asOfError: keepError ? this.snapshot.asOfError : null,
      });
      // Opened at a past date: the dates of every line come from the overview at Now.
      if (this.allTicks === null) void this.loadTicks();
      // The vaults already drawn are drawn again at the new date; the old notes stay
      // on screen until their answer arrives.
      for (const [id, state] of reload) {
        if (overview.vaults.some((v) => v.id === id)) void this.fetchVault(id, state.folder, true);
      }
      return true;
    } catch (error) {
      if (isAbort(error) || generation !== this.generation) return false;
      const failure = toApiError(error);
      if (failure.code === 'invalid_argument' && asOf !== null && failure.field !== 'vault') {
        // The last good date stays; the server's message says why (spec 8.1). With no
        // map yet, the last good date is Now.
        this.set({ pendingAsOf: undefined, asOfError: failure });
        if (!this.snapshot.overview) return this.load(null, true).then(() => false);
        // Only listings invalidated by this date change need restarting.
        // Those begun while the date was pending still use the accepted map.
        for (const [id, state] of this.snapshot.vaults) {
          if (previousListings.get(id) !== this.listings.get(id)) continue;
          if (state.refreshing || state.status === 'loading') {
            void this.fetchVault(id, state.folder, state.refreshing === true);
          }
        }
      } else {
        this.set({
          status: this.snapshot.overview ? 'ready' : 'error',
          error: this.held(failure),
          pendingAsOf: undefined,
        });
      }
      return false;
    }
  }

  /**
   * Reads the map again at the date shown, for a memory that changed under the open
   * page: the overview, then each vault drawn, which stays on screen until its new
   * listing has arrived. Nothing says that it is being read: no loading state, no
   * `refreshing`, and an answer that says what is shown already changes nothing, so the
   * page is not drawn again for it. A failure changes nothing either: the map shown
   * stays, and the next change asks again. Nothing is asked while there is no map yet,
   * while another date is on its way or while an overview's failure is shown: those are
   * answered by the load under way, or by the person's Try again.
   */
  async refresh(): Promise<void> {
    const { overview: shown, asOf } = this.snapshot;
    if (!shown || this.snapshot.pendingAsOf !== undefined || this.snapshot.error) return;
    if (this.refreshingOverview) return;
    const generation = this.generation;
    const stale = () => generation !== this.generation;
    this.refreshingOverview = true;
    try {
      const graph = await this.fetch(asOf === null ? {} : { as_of: asOf }, stale);
      if (stale()) return;
      if (asOf === null) this.allTicks = graph.ticks;
      const overview = this.overviewOf(graph);
      // The same map keeps its object, so nothing that depends on it is worked out again.
      if (JSON.stringify(overview) !== JSON.stringify(this.snapshot.overview)) {
        this.set({ overview });
      }
      for (const [id, state] of this.snapshot.vaults) {
        // A listing under way brings the vault itself; a failed one waits for Try again.
        if (state.status !== 'ready' || state.refreshing || this.quietListings.has(id)) continue;
        if (!overview.vaults.some((v) => v.id === id)) continue;
        this.quietListings.add(id);
        void this.fetchVault(id, state.folder, true, true).finally(() =>
          this.quietListings.delete(id),
        );
      }
    } catch (error) {
      // The map shown stays. If the server asked for time, no view reads before then.
      if (!isAbort(error)) quietFailure(error);
    } finally {
      this.refreshingOverview = false;
    }
  }

  /** The overview an answer of the whole map gives. */
  private overviewOf(graph: Graph): Overview {
    return {
      // Only vaults the session reads, even if an answer named another (spec 8.1).
      vaults: graph.vaults
        .filter((v) => this.readable.has(v.id))
        .map((v) => ({ id: v.id, notes: v.notes })),
      reefs: graph.reefs.map((r) => r.repo),
      ticks: this.allTicks ?? mergeTicks(this.snapshot.overview?.ticks ?? [], graph.ticks),
      resolved: graph.resolved ?? null,
      cut: graph.cut === true,
    };
  }

  /** The ticks of the overview at Now, for a map opened at a past date. */
  private async loadTicks() {
    if (this.askingTicks) return;
    this.askingTicks = true;
    try {
      const graph = await this.fetch({}, () => this.allTicks !== null);
      if (this.allTicks !== null) return;
      this.allTicks = graph.ticks;
      const overview = this.snapshot.overview;
      if (overview) this.set({ overview: { ...overview, ticks: graph.ticks } });
    } catch {
      // The scrubber keeps the ticks it has; the next load at Now brings them all.
    } finally {
      this.askingTicks = false;
    }
  }

  /** Changes the date the map shows; null is Now. */
  setAsOf(asOf: string | null): Promise<boolean> {
    return this.load(asOf);
  }

  /** Clears a refused date's message. */
  clearAsOfError() {
    if (this.snapshot.asOfError) this.set({ asOfError: null });
  }

  /**
   * Makes sure a vault's notes are loaded (it was focused, expanded or zoomed into).
   * `keep` are vaults on screen, which are not evicted to make room.
   */
  ensureVault(id: string, keep: readonly string[] = []) {
    const overview = this.snapshot.overview;
    const listed = overview?.vaults.find((v) => v.id === id);
    if (!listed) return;
    this.touch(id);
    const existing = this.snapshot.vaults.get(id);
    // A vault the server refused for a while is asked for again only by Try again (spec
    // 9), not by the view coming back to it.
    const refusal = existing?.status === 'error' ? existing.error : null;
    if (refusal && (refusal.status === 429 || refusal.status === 503)) return;
    if (existing && existing.status !== 'error') {
      // A vault that stopped at the cap gets the rest once it is focused and room can be
      // made (spec 12); one that cannot fit whole keeps what it has.
      if (!existing.partial || existing.folder !== null || this.refilling.has(id)) return;
      this.makeRoom(listed.notes - existing.loaded, new Set([id, ...keep]));
      if (this.snapshot.held >= MEMORY_CAP) return;
      this.refilling.add(id);
      void this.fetchVault(id, null, true).finally(() => this.refilling.delete(id));
      return;
    }
    if (this.isListing(id)) return;
    // Notes drawn before the failure stay until the new answer, as on a new date.
    const drawn = existing?.loaded ?? 0;
    this.makeRoom(listed.notes - drawn, new Set([id, ...keep]));
    void this.fetchVault(id, drawn > 0 ? (existing?.folder ?? null) : null, drawn > 0);
  }

  /** Loads only one top folder of a vault: for a vault too big to hold whole (spec 12). */
  loadFolder(id: string, folder: string | null, keep: readonly string[] = []) {
    const listed = this.snapshot.overview?.vaults.find((v) => v.id === id);
    if (!listed) return;
    this.touch(id);
    // The folder's size is not known before it is listed: make what room can be made
    // from vaults not on screen, as for the whole vault.
    this.makeRoom(
      listed.notes - (this.snapshot.vaults.get(id)?.loaded ?? 0),
      new Set([id, ...keep]),
    );
    void this.fetchVault(id, folder, false);
  }

  /** Tries again whatever failed: the overview, or a vault. */
  retry() {
    if (this.snapshot.status === 'error' || this.snapshot.error) {
      void this.load(this.snapshot.asOf);
      return;
    }
    for (const [id, state] of this.snapshot.vaults) {
      if (state.status === 'error' && !this.isListing(id))
        void this.fetchVault(id, state.folder, state.loaded > 0);
    }
  }

  /**
   * Whether an answer for this vault is on its way that will be used. `refreshing` does not
   * say: it stays on a vault whose listing was left behind by a new date.
   */
  private isListing(id: string): boolean {
    const stale = this.underWay.get(id);
    return stale !== undefined && !stale();
  }

  private touch(id: string) {
    const at = this.recent.indexOf(id);
    if (at >= 0) this.recent.splice(at, 1);
    this.recent.push(id);
    this.evicted.delete(id);
  }

  /** Drops the least recently used vaults until `needed` more notes fit under the cap. */
  private makeRoom(needed: number, keep: ReadonlySet<string>) {
    let held = this.snapshot.held;
    if (held + needed <= MEMORY_CAP) return;
    const vaults = new Map(this.snapshot.vaults);
    for (const id of [...this.recent]) {
      if (held + needed <= MEMORY_CAP) break;
      if (keep.has(id)) continue;
      const state = vaults.get(id);
      if (!state) continue;
      held -= state.loaded;
      vaults.delete(id);
      // Its listing, if still running, stops here: its pages are dropped.
      this.listings.set(id, (this.listings.get(id) ?? 0) + 1);
      this.evicted.add(id);
      this.recent.splice(this.recent.indexOf(id), 1);
    }
    this.set({ vaults });
  }

  private putVault(id: string, state: VaultState) {
    const vaults = new Map(this.snapshot.vaults);
    vaults.set(id, state);
    this.set({ vaults });
  }

  /**
   * Lists a vault's notes. `refresh` keeps the notes drawn until the new listing is
   * whole. `quiet`, with it, is store.refresh's listing: the vault's state changes only
   * when the new listing is whole and differs from the one drawn, and not when it fails.
   */
  private async fetchVault(id: string, folder: string | null, refresh: boolean, quiet = false) {
    const generation = this.generation;
    const listing = (this.listings.get(id) ?? 0) + 1;
    this.listings.set(id, listing);
    const stale = () => generation !== this.generation || this.listings.get(id) !== listing;
    this.underWay.set(id, stale);
    const ended = () => {
      if (this.underWay.get(id) === stale) this.underWay.delete(id);
    };
    const asOf = this.snapshot.asOf;
    const previous = this.snapshot.vaults.get(id);
    const total = this.snapshot.overview?.vaults.find((v) => v.id === id)?.notes ?? 0;
    // The vault's folder names stay known while it is listed again.
    let folderIndex = previous?.folderIndex ?? null;
    // A refresh keeps the old notes on screen until the new ones arrive.
    if (!refresh || !previous) this.putVault(id, emptyVault(total, folder, asOf, folderIndex));
    else if (!quiet) this.putVault(id, { ...previous, refreshing: true });
    const folders = new Map<string, GraphFolder>();
    let sources: VaultState['sources'] = [];
    const edges: GraphEdge[] = [];
    let loaded = 0;
    let cursor: string | undefined;
    let notice: string | null = null;
    let restarted = false;
    let cut = false;
    let vaultTotal = total;
    // Others' notes count against the cap too.
    const othersHeld = () => {
      let n = 0;
      for (const [other, s] of this.snapshot.vaults) if (other !== id) n += s.loaded;
      return n;
    };
    try {
      for (;;) {
        const query: GraphQuery = { vault: id };
        if (asOf !== null) query.as_of = asOf;
        if (folder !== null) query.folder = folder;
        if (cursor !== undefined) query.cursor = cursor;
        let page: Graph;
        try {
          page = await this.fetch(query, stale);
        } catch (error) {
          const failure = toApiError(error);
          if (failure.code === 'cursor_expired' && !restarted) {
            // The listing changed under us: start again from the first page, and say so.
            restarted = true;
            notice =
              'The vault changed while it loaded, so its notes were listed again from the start.';
            folders.clear();
            edges.length = 0;
            loaded = 0;
            cut = false;
            cursor = undefined;
            continue;
          }
          throw error;
        }
        if (stale()) return;
        const vault = page.vaults.find((v) => v.id === id);
        if (page.cut) cut = true;
        // Never more than the cap in memory: a page that would cross it is kept only
        // up to the cap, and the rest of the vault is not drawn (spec 12).
        const room = Math.max(0, MEMORY_CAP - othersHeld() - loaded);
        let over = false;
        if (vault) {
          vaultTotal = vault.notes;
          const kept = keepUpTo(vault.folders ?? [], room);
          over = kept.dropped > 0;
          mergeFolders(folders, kept.folders);
          // Sources and the folder index come on a listing's first page; later pages
          // carry an empty list of sources and no index.
          if (cursor === undefined && vault.sources) sources = vault.sources;
          if (cursor === undefined && vault.folder_index)
            folderIndex = vault.folder_index.map(({ path, notes }) => ({ path, notes }));
          loaded += kept.count;
        }
        edges.push(...page.edges);
        const partial = over || (page.more && loaded + othersHeld() >= MEMORY_CAP);
        // A page that says there is more but gives no cursor ends the listing.
        const done = !page.more || partial || page.cursor === undefined;
        if (done) ended();
        if (done || !refresh) {
          const sorted = [...folders.values()].sort((a, b) =>
            a.path < b.path ? -1 : a.path > b.path ? 1 : 0,
          );
          // A refresh keeps its pages to itself, so another vault may have taken the room
          // they counted on.
          const fits = keepUpTo(sorted, Math.max(0, MEMORY_CAP - othersHeld()));
          const next: VaultState = {
            status: done ? 'ready' : 'loading',
            folders: fits.folders,
            folderIndex,
            sources,
            edges: [...edges],
            loaded: fits.count,
            total: vaultTotal,
            folder,
            asOf,
            partial: partial || fits.dropped > 0,
            cut,
            error: null,
            // A quiet listing that had to start over says nothing: nobody asked for it.
            notice: quiet ? (previous?.notice ?? null) : notice,
          };
          const drawn = this.snapshot.vaults.get(id);
          // The same listing keeps its object, so the map is not laid out again.
          if (!quiet || !drawn || !sameListing(drawn, next)) this.putVault(id, next);
        }
        if (done) return;
        cursor = page.cursor;
      }
    } catch (error) {
      ended();
      if (stale()) return;
      const current = this.snapshot.vaults.get(id);
      if (isAbort(error)) {
        if (current?.refreshing) this.putVault(id, { ...current, refreshing: false });
        return;
      }
      const failure = toApiError(error);
      // Nothing of the vault was changed for a quiet listing: it stays as drawn.
      if (quiet && current?.status === 'ready') {
        quietFailure(failure);
        return;
      }
      this.putVault(id, {
        ...(current ?? emptyVault(total, folder, asOf, folderIndex)),
        status: 'error',
        refreshing: false,
        error: this.held(failure),
      });
    }
  }
}

/**
 * A vault is drawn once its listing is in, so its notes take their places once and keep
 * them (spec 8.1); the tree lists them as they come. A listing that failed part way is
 * drawn with the notes it had.
 */
function drawnOf(vaults: ReadonlyMap<string, VaultState>): DrawnVault[] {
  return [...vaults]
    .filter(([, v]) => v.loaded > 0 && v.status !== 'loading')
    .map(([id, { folders, sources, edges, asOf }]) => ({ id, folders, sources, edges, asOf }));
}

/** Whether both hold the very same parts: a listing's are never changed, only put in anew. */
function sameDrawn(a: readonly DrawnVault[], b: readonly DrawnVault[]): boolean {
  return (
    a.length === b.length &&
    a.every((vault, at) => {
      const other = b[at];
      return (
        vault.id === other?.id &&
        vault.folders === other.folders &&
        vault.sources === other.sources &&
        vault.edges === other.edges &&
        vault.asOf === other.asOf
      );
    })
  );
}

/** Whether two states of a vault say the same: `refreshing`, never set by one, aside. */
function sameListing(a: VaultState, b: VaultState): boolean {
  const told = (state: VaultState) => JSON.stringify({ ...state, refreshing: undefined });
  return told(a) === told(b);
}

/** The dates of both lists, once each, oldest first. */
function mergeTicks(a: readonly string[], b: readonly string[]): string[] {
  return [...new Set([...a, ...b])].sort();
}

/** One store for the atlas page's lifetime; it loads the overview at the given date. */
export function useAtlasStore(
  source: GraphSource,
  readable: readonly string[],
  initialAsOf: string | null,
): { store: AtlasStore; snapshot: AtlasSnapshot } {
  const key = readable.join('\n');
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the store is rebuilt only when the source or the readable vaults change
  const store = useMemo(() => new AtlasStore(source, readable), [source, key]);
  useEffect(() => {
    void store.load(initialAsOf);
    return () => {
      store.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the first date only; later ones go through setAsOf
  }, [store]);
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot);
  return { store, snapshot };
}
