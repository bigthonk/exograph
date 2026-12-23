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
// keeps a cursor of a listing it has shown and asks with it again; the server refuses a
// cursor once any readable note has changed, and only then are the vaults held listed
// again. A vault revision in the overview would say the same for less (README.md).

import { ApiError } from '../../../api/client';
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
}

function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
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
  /** A cursor of each held vault's last whole listing, when it had more than one page. */
  private readonly probes = new Map<string, string>();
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
        this.probes.delete(id);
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
      return await this.source.graph(query, { signal });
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
   * Looks for changes: when a readable note has changed since the vaults held were
   * listed (or always, with `all`), reads the overview again and lists each of them
   * again behind the notes shown. A vault whose last listing failed is listed again
   * either way.
   */
  async refresh(all = false): Promise<void> {
    const held = () =>
      [...this.snapshot.vaults]
        .filter(([, state]) => state.status !== 'loading' && !state.refreshing)
        .map(([id]) => id);
    if (all || (await this.changed(held()))) {
      if (!(await this.load())) return;
      await Promise.all(held().map((id) => this.list(id)));
      return;
    }
    const failed = held().filter((id) => {
      const state = this.snapshot.vaults.get(id);
      return state?.status === 'error' || state?.stale === true;
    });
    await Promise.all(failed.map((id) => this.list(id)));
  }

  /**
   * Whether any readable note may have changed since these vaults were listed. One
   * request: a kept cursor asked again, which the server answers only while nothing has
   * changed. Without one (every vault held fits a page, or none is held) it says yes,
   * and listing them again costs a request each.
   */
  private async changed(ids: readonly string[]): Promise<boolean> {
    for (const id of ids) {
      const cursor = this.probes.get(id);
      if (cursor === undefined) continue;
      try {
        await this.ask({ vault: id, cursor });
        return false;
      } catch (error) {
        if (isAbort(error)) return false;
        // Refused as expired: something changed. Any other failure: the listing will say.
        return true;
      }
    }
    return true;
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
      this.probes.delete(other);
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
    // The cursor the first page gave, kept when the listing gets through.
    let second: string | undefined;
    let pages = 0;
    let restarts = 0;
    let cut = false;
    let over = false;
    try {
      for (;;) {
        const query: GraphQuery = { vault: id };
        if (cursor !== undefined) query.cursor = cursor;
        let page: Graph;
        try {
          page = await this.ask(query);
        } catch (error) {
          if (toApiError(error).code !== 'cursor_expired') throw error;
          if (stale()) return;
          restarts += 1;
          if (restarts > (hadNotes ? REFRESH_RESTARTS : MAX_RESTARTS)) {
            // The vault keeps changing: settle for the notes shown, and say so.
            state = { ...state, status: 'ready', refreshing: false, stale: true, restarts };
            this.put(id, state);
            return;
          }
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
        if (cursor === undefined) second = page.cursor;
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
          if (second === undefined) this.probes.delete(id);
          else this.probes.set(id, second);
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
