// The prototype's loader (issue 423: progressive detail): a vault is shown from the
// first page of its listing, a listing made again is merged into what is shown, and a
// vault that changes under its listing keeps what it has instead of failing. It keeps
// the production store's limits.

import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../../api/client';
import { MAX_IN_FLIGHT, type GraphSource } from '../../data';
import type { Graph, GraphQuery } from '../../types';
import { listingPages, seededPaths } from '../listing-fixture';
import { MAX_RESTARTS, ProgressiveStore, REFRESH_RESTARTS, type ProgressiveVault } from './loader';

const A = 'team/platform';
const B = 'team/payments';

/** A server over vaults that tests change: a cursor is good for one version of them. */
class World implements GraphSource {
  version = 0;
  readonly vaults = new Map<string, string[]>();
  readonly queries: GraphQuery[] = [];
  pageSize = 50;
  delayMs = 0;
  /** Runs before each answer; may change the world or throw. */
  before: (query: GraphQuery) => void = () => undefined;
  inFlight = 0;
  peak = 0;

  /** A write: the vault's notes are these now, and every cursor issued before is refused. */
  write(vault: string, paths: string[]) {
    this.vaults.set(vault, paths);
    this.version += 1;
  }

  async graph(query: GraphQuery, options?: { signal?: AbortSignal }): Promise<Graph> {
    this.queries.push({ ...query });
    this.inFlight += 1;
    this.peak = Math.max(this.peak, this.inFlight);
    try {
      await new Promise((done) => setTimeout(done, this.delayMs));
      if (options?.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      this.before(query);
      if (query.vault === undefined) {
        return {
          vaults: [...this.vaults].map(([id, paths]) => ({ id, notes: paths.length })),
          reefs: [],
          edges: [],
          ticks: [],
          more: false,
        };
      }
      let at = 0;
      if (query.cursor !== undefined) {
        const [version, page] = query.cursor.split(':').map(Number);
        if (version !== this.version) {
          throw new ApiError(410, 'cursor_expired', 'The vault changed.', undefined, 'cursor');
        }
        at = page ?? 0;
      }
      const pages = listingPages(query.vault, this.vaults.get(query.vault) ?? [], {
        pageSize: this.pageSize,
      });
      const page = pages[at];
      if (!page) throw new ApiError(400, 'invalid_argument', 'No such page.');
      return page.more ? { ...page, cursor: `${String(this.version)}:${String(at + 1)}` } : page;
    } finally {
      this.inFlight -= 1;
    }
  }
}

function world(vaults: Record<string, number>): World {
  const made = new World();
  for (const [id, notes] of Object.entries(vaults)) made.vaults.set(id, seededPaths(id, notes));
  return made;
}

const paths = (state: ProgressiveVault | undefined) =>
  (state?.folders ?? []).flatMap((f) => f.notes.map((n) => n.path)).sort();

/** Every state a vault went through, as the page saw them. */
function watch(store: ProgressiveStore, id: string): ProgressiveVault[] {
  const seen: ProgressiveVault[] = [];
  store.subscribe(() => {
    const state = store.getSnapshot().vaults.get(id);
    if (state && seen.at(-1) !== state) seen.push(state);
  });
  return seen;
}

async function settled(store: ProgressiveStore, id: string): Promise<ProgressiveVault> {
  return vi.waitFor(() => {
    const state = store.getSnapshot().vaults.get(id);
    if (!state || state.status === 'loading' || state.refreshing) throw new Error('listing');
    return state;
  });
}

async function open(source: World, id: string, options: { cap?: number } = {}) {
  const store = new ProgressiveStore(source, [...source.vaults.keys()], options);
  await store.load();
  const seen = watch(store, id);
  store.focus(id);
  const state = await settled(store, id);
  return { store, seen, state };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('the progressive loader', () => {
  it('shows a vault from the first page of its listing', async () => {
    const source = world({ [A]: 120 });
    const { seen, state } = await open(source, A);
    expect(seen.map((s) => [s.status, s.loaded, s.pages])).toEqual([
      ['loading', 0, 0],
      ['loading', 50, 1],
      ['loading', 100, 2],
      ['ready', 120, 3],
    ]);
    // Every folder is known, with its count, from the first page on.
    expect(seen[1]?.folderIndex?.reduce((n, f) => n + f.notes, 0)).toBe(120);
    expect(state).toMatchObject({ total: 120, partial: false, stale: false, restarts: 0 });
    expect(paths(state)).toEqual([...(source.vaults.get(A) ?? [])].sort());
    expect(source.queries).toEqual([
      {},
      { vault: A },
      { vault: A, cursor: '0:1' },
      { vault: A, cursor: '0:2' },
    ]);
  });

  it('lists a vault once, however often it is focused', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    store.focus(A);
    store.focus(A);
    await settled(store, A);
    expect(source.queries.filter((q) => q.vault === A && q.cursor === undefined)).toHaveLength(1);
  });

  it('stops at the memory cap and says the listing is partial', async () => {
    const source = world({ [A]: 120 });
    const { store, state } = await open(source, A, { cap: 80 });
    expect(state).toMatchObject({ status: 'ready', loaded: 80, total: 120, partial: true });
    expect(store.getSnapshot().held).toBe(80);
    // It does not ask for pages it could not keep.
    expect(source.queries).toHaveLength(3);
  });

  it('starts again when the vault changed under the listing, keeping what is shown', async () => {
    const source = world({ [A]: 120 });
    let changed = false;
    source.before = (query) => {
      if (query.cursor === '0:2' && !changed) {
        changed = true;
        source.version += 1;
      }
    };
    const { seen, state } = await open(source, A);
    expect(state).toMatchObject({ status: 'ready', loaded: 120, restarts: 1, stale: false });
    // What was shown never went away while the listing started again.
    const loaded = seen.map((s) => s.loaded);
    expect(loaded).toEqual([...loaded].sort((x, y) => x - y));
    expect(seen.some((s) => s.restarts === 1 && s.status === 'loading' && s.loaded === 100)).toBe(
      true,
    );
  });

  it('settles for what it has when the vault keeps changing', async () => {
    const source = world({ [A]: 120 });
    source.before = (query) => {
      // A write lands before every second page.
      if (query.cursor !== undefined) source.version += 1;
    };
    const { state } = await open(source, A);
    expect(state).toMatchObject({
      status: 'ready',
      stale: true,
      loaded: 50,
      total: 120,
      restarts: MAX_RESTARTS,
      error: null,
    });
    // One first page and one refused second page for the listing and each restart.
    expect(source.queries.filter((q) => q.vault === A)).toHaveLength((MAX_RESTARTS + 1) * 2);
  });

  it('gives way sooner when the listing is behind notes that are shown', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.before = (query) => {
      if (query.cursor !== undefined) source.version += 1;
    };
    const from = source.queries.length;
    await store.refresh(true);
    const state = await settled(store, A);
    expect(state).toMatchObject({
      status: 'ready',
      stale: true,
      loaded: 120,
      restarts: REFRESH_RESTARTS,
    });
    expect(source.queries.slice(from).filter((q) => q.vault === A)).toHaveLength(
      (REFRESH_RESTARTS + 1) * 2,
    );
    // The next look for changes lists it again, and it gets through once writes stop.
    source.before = () => undefined;
    await store.refresh();
    expect(await settled(store, A)).toMatchObject({ stale: false, loaded: 120, restarts: 0 });
  });

  it('merges a later listing into what is shown, and drops a note that is gone', async () => {
    const source = world({ [A]: 120 });
    const { store, seen } = await open(source, A);
    const before = source.vaults.get(A) ?? [];
    const gone = before[60] ?? '';
    // One note gone and one new: the vault's count is what it was.
    source.write(A, [...before.filter((p) => p !== gone), 'decisions/aaa-new.md']);
    seen.length = 0;
    await store.refresh();
    const state = await settled(store, A);
    expect(paths(state)).toEqual([...(source.vaults.get(A) ?? [])].sort());
    expect(state).toMatchObject({ loaded: 120, total: 120, refreshing: false, stale: false });
    // While the new listing came in, every note stayed on the map.
    const during = seen.filter((s) => s.refreshing);
    expect(during.length).toBeGreaterThan(1);
    for (const s of during) {
      expect(s.status).toBe('ready');
      expect(s.loaded).toBeGreaterThanOrEqual(120);
    }
    expect(during.some((s) => paths(s).includes('decisions/aaa-new.md'))).toBe(true);
    expect(paths(during.at(-1))).toContain(gone);
  });

  it('asks one question while nothing has changed, and lists again when something has', async () => {
    const source = world({ [A]: 120, [B]: 60 });
    const { store } = await open(source, A);
    store.focus(B);
    await settled(store, B);
    let from = source.queries.length;
    await store.refresh();
    // The cursor kept from the listing of A is still good: nothing changed.
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
    // A write to the other vault, which keeps its count of notes.
    const [first = '', ...rest] = source.vaults.get(B) ?? [];
    source.write(B, [...rest, 'decisions/renamed.md']);
    expect(first).not.toBe('');
    from = source.queries.length;
    await store.refresh();
    expect(source.queries.slice(from, from + 2)).toEqual([{ vault: A, cursor: '0:1' }, {}]);
    expect(new Set(source.queries.slice(from + 2).map((q) => q.vault))).toEqual(new Set([A, B]));
    expect(paths(await settled(store, B))).toContain('decisions/renamed.md');
    expect(paths(store.getSnapshot().vaults.get(B))).not.toContain(first);
    // The new listing left a new cursor to ask with.
    from = source.queries.length;
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '1:1' }]);
    from = source.queries.length;
    await store.refresh(true);
    expect(new Set(source.queries.slice(from).map((q) => q.vault))).toEqual(
      new Set([undefined, A, B]),
    );
  });

  it('sees a write made between two listings, whichever vault was listed last', async () => {
    const source = world({ [A]: 120, [B]: 40 });
    // The small vault is listed, then written to, then the large one is listed: its
    // cursor is newer than the write.
    const { store } = await open(source, B);
    source.write(B, [...(source.vaults.get(B) ?? []), 'decisions/aaa-new.md']);
    store.focus(A);
    await settled(store, A);
    expect(paths(store.getSnapshot().vaults.get(B))).not.toContain('decisions/aaa-new.md');
    let from = source.queries.length;
    await store.refresh();
    // Nothing changed since the cursor of A, so A stays; B was listed before it, and
    // the overview is read again for its count.
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '1:1' }, {}, { vault: B }]);
    expect(paths(await settled(store, B))).toContain('decisions/aaa-new.md');
    expect(store.getSnapshot().overview?.vaults.find((v) => v.id === B)?.notes).toBe(41);
    // B is now listed after the cursor: the next look asks one question.
    from = source.queries.length;
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '1:1' }]);
  });

  it('asks with the oldest cursor it keeps', async () => {
    const source = world({ [A]: 120, [B]: 120 });
    const { store } = await open(source, A);
    source.write('org', ['decisions/elsewhere.md']);
    store.focus(B);
    await settled(store, B);
    const from = source.queries.length;
    await store.refresh();
    // The cursor of A is from before the write: it is refused, and both are listed again.
    expect(source.queries.slice(from, from + 2)).toEqual([{ vault: A, cursor: '0:1' }, {}]);
    expect(new Set(source.queries.slice(from + 2).map((q) => q.vault))).toEqual(new Set([A, B]));
  });

  it('leaves the server alone for as long as a busy answer asked', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    const now = vi.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    source.before = () => {
      throw new ApiError(503, 'internal', 'Busy.', undefined, undefined, 30);
    };
    let from = source.queries.length;
    await store.refresh();
    // The one question was refused, and nothing was asked after it.
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
    expect(store.getSnapshot().error?.status).toBe(503);
    // The notes shown stay shown.
    expect(store.getSnapshot().vaults.get(A)?.loaded).toBe(120);
    source.before = () => undefined;
    from = source.queries.length;
    // Twenty-nine seconds later the timer's look asks nothing.
    now.mockReturnValue(1_029_000);
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([]);
    now.mockReturnValue(1_030_000);
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
    expect(store.getSnapshot().error).toBeNull();
    expect((await settled(store, A)).status).toBe('ready');
  });

  it('holds back a vault focused while the server asked to be left alone', async () => {
    const source = world({ [A]: 120, [B]: 40 });
    const { store } = await open(source, A);
    const asked: number[] = [];
    let busy = true;
    source.before = () => {
      asked.push(performance.now());
      if (!busy) return;
      busy = false;
      // A tenth of a second.
      throw new ApiError(429, 'internal', 'Slow down.', undefined, undefined, 0.1);
    };
    await store.refresh();
    store.focus(B);
    expect((await settled(store, B)).loaded).toBe(40);
    // The refused question, then the listing of B, no sooner than the server asked.
    expect(asked).toHaveLength(2);
    expect((asked[1] ?? 0) - (asked[0] ?? 0)).toBeGreaterThanOrEqual(95);
  });

  it('holds back the requests queued for their turn when the server asks for time', async () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f'];
    const source = world(Object.fromEntries(ids.map((id) => [id, 40])));
    const store = new ProgressiveStore(source, ids);
    await store.load();
    source.delayMs = 20;
    const sent: Array<[vault: string | undefined, at: number]> = [];
    let refusedAt = 0;
    const graph = source.graph.bind(source);
    source.graph = (query, options) => {
      sent.push([query.vault, performance.now()]);
      return graph(query, options);
    };
    source.before = (query) => {
      if (query.vault !== 'a' || refusedAt > 0) return;
      refusedAt = performance.now();
      // A fifth of a second.
      throw new ApiError(429, 'internal', 'Slow down.', undefined, undefined, 0.2);
    };
    // Four go out at once; two wait for their turn.
    for (const id of ids) store.focus(id);
    for (const id of ids.slice(1)) expect((await settled(store, id)).loaded).toBe(40);
    expect(source.peak).toBeLessThanOrEqual(MAX_IN_FLIGHT);
    expect(store.getSnapshot().vaults.get('a')?.status).toBe('error');
    const late = sent.filter(([, at]) => at > refusedAt);
    expect(late.map(([vault]) => vault).sort()).toEqual(['e', 'f']);
    for (const [, at] of late) expect(at - refusedAt).toBeGreaterThanOrEqual(190);
  });

  it('leaves a vault whose listing failed to the person', async () => {
    const source = world({ [A]: 120, [B]: 40 });
    const { store } = await open(source, A);
    source.before = (query) => {
      if (query.vault === B) throw new ApiError(500, 'internal', 'Broken.');
    };
    store.focus(B);
    expect((await settled(store, B)).status).toBe('error');
    let from = source.queries.length;
    await store.refresh();
    // The timer's look asks its one question and does not try the failed vault again.
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
    source.before = () => undefined;
    from = source.queries.length;
    store.focus(B);
    expect((await settled(store, B)).loaded).toBe(40);
    expect(source.queries.slice(from)).toEqual([{ vault: B }]);
  });

  it('leaves a vault whose listing failed part-way to the person too', async () => {
    const source = world({ [A]: 450 });
    const store = new ProgressiveStore(source, [A]);
    await store.load();
    source.before = (query) => {
      if (query.vault === A && query.cursor !== undefined) {
        throw new ApiError(500, 'internal', 'Broken.');
      }
    };
    store.focus(A);
    const kept = await settled(store, A);
    // The first page stays, with the failure named beside it.
    expect(kept).toMatchObject({ status: 'ready', loaded: 50, stale: true });
    expect(kept.error?.message).toBe('Broken.');
    const from = source.queries.length;
    await store.refresh();
    await store.refresh();
    // Each look reads the overview, having no cursor to ask with, and lists nothing.
    expect(source.queries.slice(from)).toEqual([{}, {}]);
    source.before = () => undefined;
    await store.refresh(true);
    expect(await settled(store, A)).toMatchObject({ loaded: 450, stale: false, error: null });
  });

  it('does not ask with the cursor of a vault whose listing failed', async () => {
    const source = world({ [A]: 120, [B]: 120 });
    const { store } = await open(source, A);
    store.focus(B);
    await settled(store, B);
    source.write('org', ['decisions/elsewhere.md']);
    source.before = (query) => {
      // A's pages after its first, of the listing made after the write.
      if (query.vault === A && query.cursor?.startsWith('1:')) {
        throw new ApiError(500, 'internal', 'Broken.');
      }
    };
    // The look finds the change and lists both again: A fails on its second page.
    await store.refresh();
    expect(await settled(store, A)).toMatchObject({ status: 'ready', stale: true });
    expect((await settled(store, A)).error?.message).toBe('Broken.');
    expect(await settled(store, B)).toMatchObject({ loaded: 120, stale: false, error: null });
    source.before = () => undefined;
    // From here on nothing changes. A's cursor is from before the write: asked again
    // it would be refused at every look, and B listed whole each time.
    for (let look = 0; look < 2; look++) {
      const from = source.queries.length;
      await store.refresh();
      expect(source.queries.slice(from)).toEqual([{ vault: B, cursor: '1:1' }]);
    }
    // The person asks: A is listed again, whole.
    await store.refresh(true);
    expect(await settled(store, A)).toMatchObject({ loaded: 120, stale: false, error: null });
  });

  it('keeps a look the person asks for while another is under way', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.delayMs = 20;
    const from = source.queries.length;
    const timer = store.refresh();
    // The timer's second look is dropped; the person's is not.
    void store.refresh();
    void store.refresh(true);
    await timer;
    const asked = source.queries.slice(from);
    // The timer's one question, then the person's look: the overview and the vault whole.
    expect(asked[0]).toEqual({ vault: A, cursor: '0:1' });
    expect(asked.slice(1, 3)).toEqual([{}, { vault: A }]);
    expect(asked.filter((q) => q.vault === undefined)).toHaveLength(1);
    expect(await settled(store, A)).toMatchObject({ loaded: 120, stale: false });
  });

  it('lets the person look while the server asked to be left alone, after the wait', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    let refusedAt = 0;
    source.before = () => {
      if (refusedAt > 0) return;
      refusedAt = performance.now();
      throw new ApiError(429, 'internal', 'Slow down.', undefined, undefined, 0.1);
    };
    expect(store.getSnapshot().waitUntil).toBeNull();
    await store.refresh();
    // The page can say until when nothing is asked.
    const until = store.getSnapshot().waitUntil;
    expect(until).not.toBeNull();
    expect((until ?? 0) - Date.now()).toBeGreaterThan(0);
    expect((until ?? 0) - Date.now()).toBeLessThanOrEqual(100);
    const from = source.queries.length;
    // The timer's look is skipped while the server asked for time.
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([]);
    const sent: number[] = [];
    const graph = source.graph.bind(source);
    source.graph = (query, options) => {
      sent.push(performance.now());
      return graph(query, options);
    };
    await store.refresh(true);
    expect(sent.length).toBeGreaterThan(0);
    for (const at of sent) expect(at - refusedAt).toBeGreaterThanOrEqual(90);
    expect(await settled(store, A)).toMatchObject({ loaded: 120, error: null });
    expect(store.getSnapshot().waitUntil).toBeNull();
  });

  it('drops a look the person asked for when it is disposed first', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.delayMs = 20;
    const from = source.queries.length;
    const timer = store.refresh();
    void store.refresh(true);
    store.dispose();
    await timer;
    await new Promise((done) => setTimeout(done, 60));
    // The timer's one question had gone out; nothing follows a dispose.
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
  });

  it('shows a failed look and asks nothing more', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.before = () => {
      throw new ApiError(500, 'internal', 'Broken.');
    };
    const from = source.queries.length;
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
    expect(store.getSnapshot().error?.status).toBe(500);
    expect((await settled(store, A)).loaded).toBe(120);
  });

  it('does not look for changes twice at once', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.delayMs = 5;
    const from = source.queries.length;
    await Promise.all([store.refresh(), store.refresh(), store.refresh()]);
    expect(source.queries.slice(from)).toEqual([{ vault: A, cursor: '0:1' }]);
  });

  it('lists a small vault again each time, having no cursor to ask with', async () => {
    const source = world({ [B]: 40 });
    const { store } = await open(source, B);
    const from = source.queries.length;
    await store.refresh();
    expect(source.queries.slice(from)).toEqual([{}, { vault: B }]);
    // With nothing held, looking for changes reads the overview.
    const empty = new ProgressiveStore(source, [B]);
    await empty.load();
    source.write(B, [...(source.vaults.get(B) ?? []), 'decisions/aaa-new.md']);
    await empty.refresh();
    expect(empty.getSnapshot().overview?.vaults).toEqual([{ id: B, notes: 41 }]);
  });

  it('drops the vault used longest ago to keep to the cap', async () => {
    const source = world({ [A]: 60, [B]: 60, org: 30 });
    const { store } = await open(source, A, { cap: 100 });
    store.focus('org');
    await settled(store, 'org');
    expect(store.getSnapshot().held).toBe(90);
    store.focus(B);
    await settled(store, B);
    // A was used longest ago; with it gone the other two fit.
    expect([...store.getSnapshot().vaults.keys()].sort()).toEqual(['org', B].sort());
    expect(store.getSnapshot().held).toBe(90);
    store.focus(A);
    const again = await settled(store, A);
    expect(again.loaded).toBe(60);
    expect(store.getSnapshot().held).toBeLessThanOrEqual(100);
  });

  it('never asks for a vault the session does not read', async () => {
    const source = world({ [A]: 60, secret: 10 });
    const store = new ProgressiveStore(source, [A]);
    await store.load();
    expect(store.getSnapshot().overview?.vaults).toEqual([{ id: A, notes: 60 }]);
    store.focus('secret');
    await new Promise((done) => setTimeout(done, 5));
    expect(source.queries).toEqual([{}]);
    expect(store.getSnapshot().vaults.size).toBe(0);
  });

  it('keeps what is shown when a later listing fails, and names the failure', async () => {
    const source = world({ [A]: 120 });
    const { store } = await open(source, A);
    source.before = (query) => {
      if (query.cursor !== undefined) throw new ApiError(503, 'internal', 'Busy.');
    };
    await store.refresh(true);
    const state = await settled(store, A);
    expect(state).toMatchObject({ status: 'ready', loaded: 120, stale: true });
    expect(state.error?.message).toBe('Busy.');
    // The next listing that gets through clears it.
    source.before = () => undefined;
    await store.refresh(true);
    expect(await settled(store, A)).toMatchObject({ stale: false, error: null, loaded: 120 });
  });

  it('says a vault could not be listed when nothing of it is shown, and tries again on focus', async () => {
    const source = world({ [A]: 120 });
    const store = new ProgressiveStore(source, [A]);
    await store.load();
    source.before = (query) => {
      if (query.vault !== undefined) throw new ApiError(500, 'internal', 'Broken.');
    };
    store.focus(A);
    const failed = await settled(store, A);
    expect(failed).toMatchObject({ status: 'error', loaded: 0, stale: false });
    expect(failed.error?.message).toBe('Broken.');
    source.before = () => undefined;
    store.focus(A);
    expect(await settled(store, A)).toMatchObject({ status: 'ready', loaded: 120, error: null });
  });

  it('keeps the overview it has when it cannot be read again', async () => {
    const source = world({ [A]: 60 });
    const failing = new ProgressiveStore(source, [A]);
    source.before = () => {
      throw new ApiError(0, 'network', 'No answer.');
    };
    expect(await failing.load()).toBe(false);
    expect(failing.getSnapshot()).toMatchObject({ status: 'error', overview: null });
    source.before = () => undefined;
    expect(await failing.load()).toBe(true);
    source.before = () => {
      throw new ApiError(0, 'network', 'No answer.');
    };
    await failing.refresh();
    const snapshot = failing.getSnapshot();
    expect(snapshot.status).toBe('ready');
    expect(snapshot.overview?.vaults).toEqual([{ id: A, notes: 60 }]);
    expect(snapshot.error?.message).toBe('No answer.');
  });

  it('has at most four requests in flight', async () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'g'];
    const source = world(Object.fromEntries(ids.map((id) => [id, 120])));
    const store = new ProgressiveStore(source, ids);
    await store.load();
    for (const id of ids) store.focus(id);
    for (const id of ids) await settled(store, id);
    source.delayMs = 2;
    source.peak = 0;
    await store.refresh(true);
    for (const id of ids) expect((await settled(store, id)).loaded).toBe(120);
    expect(source.peak).toBe(MAX_IN_FLIGHT);
    expect(source.inFlight).toBe(0);
  });

  it('stops asking when it is disposed, and can load again', async () => {
    const source = world({ [A]: 120 });
    source.delayMs = 2;
    const store = new ProgressiveStore(source, [A]);
    await store.load();
    let disposed = false;
    store.subscribe(() => {
      if (!disposed && store.getSnapshot().vaults.get(A)?.loaded === 50) {
        disposed = true;
        store.dispose();
      }
    });
    store.focus(A);
    await vi.waitFor(() => {
      expect(disposed).toBe(true);
    });
    const asked = source.queries.length;
    await new Promise((done) => setTimeout(done, 30));
    // The request in flight was the last, and the half-made listing is forgotten.
    expect(source.queries).toHaveLength(asked);
    expect(store.getSnapshot().vaults.has(A)).toBe(false);
    expect(store.getSnapshot().held).toBe(0);
    store.focus(A);
    expect(await settled(store, A)).toMatchObject({ status: 'ready', loaded: 120 });
  });
});
