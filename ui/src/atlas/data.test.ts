// Loading the graph (design spec 8.1, 9, 12): the overview, vaults on demand, paging,
// at most 4 requests in flight and 2,000 notes in memory, refused dates and expired
// cursors, and never a vault outside the session's reach.

import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { AtlasStore, MAX_IN_FLIGHT, MEMORY_CAP, sourceFor, type GraphSource } from './data';
import { asOfDay } from './day';
import { answerFromWorld, makeFixtureWorld, sampleSource } from './fixture';
import type { Graph, GraphFolder, GraphQuery } from './types';
import { publishMemoryChange, subscribeMemoryReadings } from '../live/changes';
import { fakeClient } from '../test/fixtures';

function recordingSource(
  answer: (query: GraphQuery) => Graph | Promise<Graph>,
): GraphSource & { queries: GraphQuery[]; inFlight: () => number; peak: () => number } {
  const queries: GraphQuery[] = [];
  let inFlight = 0;
  let peak = 0;
  return {
    queries,
    inFlight: () => inFlight,
    peak: () => peak,
    graph: async (query) => {
      queries.push(query);
      inFlight += 1;
      peak = Math.max(peak, inFlight);
      try {
        await new Promise((r) => setTimeout(r, 1));
        return await answer(query);
      } finally {
        inFlight -= 1;
      }
    },
  };
}

async function settle(store: AtlasStore) {
  for (let i = 0; i < 200; i++) {
    await new Promise((r) => setTimeout(r, 2));
    const s = store.getSnapshot();
    const busy =
      s.pendingAsOf !== undefined || [...s.vaults.values()].some((v) => v.status === 'loading');
    if (!busy && s.status !== 'loading') return;
  }
  throw new Error('the store did not settle');
}

async function until(done: () => boolean) {
  for (let i = 0; i < 500; i++) {
    if (done()) return;
    await new Promise((r) => setTimeout(r, 2));
  }
  throw new Error('it never happened');
}

describe('the atlas data', () => {
  it('keeps listings started while a rejected date is pending', async () => {
    const world = makeFixtureWorld(['eng'], 3);
    let rejectDate: (() => void) | undefined;
    let finish: (() => void) | undefined;
    const source = recordingSource((query) => {
      if (query.as_of) {
        return new Promise<Graph>((_, reject) => {
          rejectDate = () => reject(new ApiError(400, 'invalid_argument', 'Invalid date'));
        });
      }
      if (!query.vault) return answerFromWorld(world, query);
      if (finish) throw new ApiError(503, 'internal', 'Duplicate request');
      return new Promise<Graph>((resolve) => {
        finish = () => resolve(answerFromWorld(world, query));
      });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    const date = store.setAsOf('main');
    await until(() => !!rejectDate);
    store.ensureVault('eng');
    await until(() => !!finish);
    rejectDate?.();
    expect(await date).toBe(false);
    finish?.();
    await settle(store);
    expect(source.queries.filter((q) => q.vault === 'eng')).toHaveLength(1);
    expect(store.getSnapshot().vaults.get('eng')?.status).toBe('ready');
  });

  it('loads the overview without notes, then a vault page by page until more is false', async () => {
    const world = makeFixtureWorld(['eng', 'shared'], 300);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 40 }));
    const store = new AtlasStore(source, ['eng', 'shared']);
    await store.load();
    const overview = store.getSnapshot().overview;
    expect(overview?.vaults.map((v) => v.id)).toEqual(['eng', 'shared']);
    expect(source.queries).toEqual([{}]);
    expect(store.getSnapshot().vaults.size).toBe(0);

    store.ensureVault('eng');
    await settle(store);
    const eng = store.getSnapshot().vaults.get('eng');
    const total = world.vaults[0]?.notes.length ?? 0;
    expect(eng?.status).toBe('ready');
    expect(eng?.loaded).toBe(total);
    const pages = source.queries.filter((q) => q.vault === 'eng');
    expect(pages.length).toBe(Math.ceil(total / 40));
    expect(pages[0]).toEqual({ vault: 'eng' });
    expect(pages[1]).toEqual({ vault: 'eng', cursor: '40' });
    // Every note arrived once.
    const paths = eng?.folders.flatMap((f) => f.notes.map((n) => n.path)) ?? [];
    expect(new Set(paths).size).toBe(total);
  });

  it('never names or requests a vault the session does not read', async () => {
    const world = makeFixtureWorld(['eng', 'secret'], 60);
    const source = recordingSource((q) => answerFromWorld(world, q));
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    expect(store.getSnapshot().overview?.vaults.map((v) => v.id)).toEqual(['eng']);
    store.ensureVault('secret');
    await settle(store);
    expect(source.queries.some((q) => q.vault === 'secret')).toBe(false);
    expect(store.getSnapshot().vaults.has('secret')).toBe(false);
  });

  it("keeps a vault's sources from its first page when later pages carry none", async () => {
    const world = makeFixtureWorld(['eng'], 300);
    const shelf = world.vaults[0]?.sources.length ?? 0;
    expect(shelf).toBeGreaterThan(0);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 40 }));
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(source.queries.filter((q) => q.vault === 'eng').length).toBeGreaterThan(1);
    expect(store.getSnapshot().vaults.get('eng')?.sources).toHaveLength(shelf);
  });

  it('keeps at most 4 requests in flight', async () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];
    const world = makeFixtureWorld(ids, 400);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 10 }));
    const store = new AtlasStore(source, ids);
    await store.load();
    for (const id of ids) store.ensureVault(id, ids);
    await settle(store);
    expect(source.peak()).toBe(MAX_IN_FLIGHT);
    expect(store.peakInFlight).toBe(MAX_IN_FLIGHT);
    expect([...store.getSnapshot().vaults.values()].every((v) => v.status === 'ready')).toBe(true);
  });

  it('leaves what is drawn alone while another vault loads, so the map is not laid out again', async () => {
    const world = makeFixtureWorld(['a', 'b'], 40);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 5 }));
    const store = new AtlasStore(source, ['a', 'b']);
    await store.load();
    store.ensureVault('a');
    await settle(store);
    const { drawn } = store.getSnapshot();
    expect(drawn.map((v) => v.id)).toEqual(['a']);
    const seen: Array<ReturnType<AtlasStore['getSnapshot']>> = [];
    store.subscribe(() => seen.push(store.getSnapshot()));
    store.ensureVault('b');
    await settle(store);
    const loading = seen.filter((s) => s.vaults.get('b')?.status === 'loading');
    // Its start, and at least one page of notes the tree lists already.
    expect(loading.some((s) => (s.vaults.get('b')?.loaded ?? 0) > 0)).toBe(true);
    for (const s of loading) expect(s.drawn).toBe(drawn);
    expect(store.getSnapshot().vaults.get('b')).toMatchObject({
      status: 'ready',
      loaded: world.vaults.find((v) => v.id === 'b')?.notes.length,
    });
    const after = store.getSnapshot().drawn;
    expect(after.map((v) => v.id)).toEqual(['a', 'b']);
    expect(after[0]?.folders).toBe(drawn[0]?.folders);
    expect(after[1]?.folders).toBe(store.getSnapshot().vaults.get('b')?.folders);
  });

  it('holds at most 2,000 notes: a bigger vault stops there and says so', async () => {
    const world = makeFixtureWorld(['huge'], 2600);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 500 }));
    const store = new AtlasStore(source, ['huge']);
    await store.load();
    store.ensureVault('huge');
    await settle(store);
    const s = store.getSnapshot();
    const huge = s.vaults.get('huge');
    expect(huge?.partial).toBe(true);
    expect(s.held).toBeLessThanOrEqual(MEMORY_CAP);
    expect(s.notDrawn).toBe((world.vaults[0]?.notes.length ?? 0) - s.held);
    // A folder of it can be drawn instead.
    const folder =
      world.vaults[0]?.notes.find((n) => n.path.includes('/'))?.path.split('/')[0] ?? '';
    store.loadFolder('huge', folder);
    await settle(store);
    const narrowed = store.getSnapshot().vaults.get('huge');
    expect(narrowed?.folder).toBe(folder);
    expect(narrowed?.folders.every((f) => f.path === folder)).toBe(true);
    expect(source.queries.at(-1)).toMatchObject({ vault: 'huge', folder });
  });

  it('makes room by dropping the vault used longest ago, never one on screen', async () => {
    const world = makeFixtureWorld(['a', 'b', 'c'], 3000);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 2000 }));
    const store = new AtlasStore(source, ['a', 'b', 'c']);
    await store.load();
    const sizes = Object.fromEntries(world.vaults.map((v) => [v.id, v.notes.length]));
    expect((sizes['a'] ?? 0) + (sizes['b'] ?? 0) + (sizes['c'] ?? 0)).toBeGreaterThan(MEMORY_CAP);
    store.ensureVault('a');
    await settle(store);
    store.ensureVault('b', ['a', 'b']);
    await settle(store);
    store.ensureVault('c', ['c']);
    await settle(store);
    const s = store.getSnapshot();
    expect(s.vaults.has('c')).toBe(true);
    expect(s.held).toBeLessThanOrEqual(MEMORY_CAP);
    // a was used longest ago, so it goes first; b stays if c fits beside it.
    expect(s.vaults.has('a')).toBe(false);
    expect(s.vaults.has('b')).toBe((sizes['b'] ?? 0) + (sizes['c'] ?? 0) <= MEMORY_CAP);
  });

  it('never goes over the cap, even when a page would cross it', async () => {
    const world = makeFixtureWorld(['huge'], 2600);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 300 }));
    const store = new AtlasStore(source, ['huge']);
    await store.load();
    store.ensureVault('huge');
    await settle(store);
    const s = store.getSnapshot();
    expect(s.held).toBe(MEMORY_CAP);
    expect(s.vaults.get('huge')?.partial).toBe(true);
    expect(s.notDrawn).toBe(2600 - MEMORY_CAP);
  });

  it('stops listing a vault it drops to make room', async () => {
    const world = makeFixtureWorld(['a', 'b'], 3000);
    const sizes = Object.fromEntries(world.vaults.map((v) => [v.id, v.notes.length]));
    expect((sizes['a'] ?? 0) + (sizes['b'] ?? 0)).toBeGreaterThan(MEMORY_CAP);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 50 }));
    const store = new AtlasStore(source, ['a', 'b']);
    await store.load();
    store.ensureVault('a');
    // a is still listing, and holds too much for b beside it, when b (on screen alone)
    // needs the room.
    await until(
      () => (store.getSnapshot().vaults.get('a')?.loaded ?? 0) > MEMORY_CAP - (sizes['b'] ?? 0),
    );
    expect(store.getSnapshot().vaults.get('a')?.status).toBe('loading');
    store.ensureVault('b', ['b']);
    await settle(store);
    const s = store.getSnapshot();
    expect(s.vaults.has('a')).toBe(false);
    expect(s.held).toBeLessThanOrEqual(MEMORY_CAP);
  });

  it('draws the rest of a capped vault once it is focused and room can be made', async () => {
    const world = makeFixtureWorld(['small', 'huge'], 3000);
    const sizes = Object.fromEntries(world.vaults.map((v) => [v.id, v.notes.length]));
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 400 }));
    const store = new AtlasStore(source, ['small', 'huge']);
    await store.load();
    store.ensureVault('small');
    await settle(store);
    store.ensureVault('huge', ['small', 'huge']);
    await settle(store);
    const capped = store.getSnapshot().vaults.get('huge');
    expect(capped?.partial).toBe(true);
    expect(capped?.loaded).toBe(MEMORY_CAP - (sizes['small'] ?? 0));
    // Focused alone: small makes way, and huge is listed again up to the cap.
    store.ensureVault('huge', ['huge']);
    // The old notes stay drawn while the vault is listed again.
    await until(() => store.getSnapshot().vaults.get('huge')?.loaded !== capped?.loaded);
    const s = store.getSnapshot();
    expect(s.vaults.has('small')).toBe(false);
    expect(s.vaults.get('huge')?.loaded).toBe(Math.min(MEMORY_CAP, sizes['huge'] ?? 0));
    expect(s.held).toBeLessThanOrEqual(MEMORY_CAP);
  });

  it('loads again after being stopped, as Strict Mode does on mount', async () => {
    // The sample source honours the abort signal, as the client does.
    const store = new AtlasStore(sampleSource(['eng'], { notes: 60, delayMs: 5 }), ['eng']);
    const first = store.load();
    store.dispose();
    expect(await first).toBe(false);
    expect(await store.load()).toBe(true);
    store.ensureVault('eng');
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.status).toBe('ready');
  });

  it('ends a listing that says there is more but gives no cursor', async () => {
    const world = makeFixtureWorld(['eng'], 60);
    const source = recordingSource((q) => {
      const page = answerFromWorld(world, q, { pageSize: 20 });
      if (q.vault === undefined) return page;
      const rest: Graph = { ...page, more: true };
      delete rest.cursor;
      return rest;
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.status).toBe('ready');
    expect(source.queries.filter((q) => q.vault === 'eng')).toHaveLength(1);
  });

  it('says so when the server cut an answer at its size limit', async () => {
    const world = makeFixtureWorld(['eng'], 60);
    const source = recordingSource((q) => {
      const page = answerFromWorld(world, q);
      return q.vault === undefined ? page : { ...page, cut: true as const };
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.cut).toBe(true);
  });

  it('keeps the last good date when the server refuses an as_of, with its message', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    const source = recordingSource((q) => answerFromWorld(world, q));
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    expect(await store.setAsOf('2025-06-01')).toBe(true);
    expect(store.getSnapshot().asOf).toBe('2025-06-01');
    expect(store.getSnapshot().overview?.resolved).toEqual({
      input: '2025-06-01',
      date: '2025-06-01',
    });
    expect(await store.setAsOf('main')).toBe(false);
    const s = store.getSnapshot();
    expect(s.asOf).toBe('2025-06-01');
    expect(s.asOfError?.code).toBe('invalid_argument');
    expect(s.asOfError?.message).toMatch(/as_of/);
    expect(s.error).toBeNull();
    store.clearAsOfError();
    expect(store.getSnapshot().asOfError).toBeNull();
  });

  it('draws loaded vaults again at a new date, keeping the old notes until they arrive', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    const source = recordingSource((q) => answerFromWorld(world, q));
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = store.getSnapshot().vaults.get('eng');
    const pending = store.setAsOf('2025-01-06');
    // The old notes stay while the new ones load.
    expect(store.getSnapshot().vaults.get('eng')).toBe(before);
    await pending;
    await settle(store);
    expect(source.queries.at(-1)).toEqual({ vault: 'eng', as_of: '2025-01-06' });
    const after = store.getSnapshot().vaults.get('eng');
    const valid =
      after?.folders.flatMap((f) => f.notes).reduce((n, x) => n + x.valid_lines, 0) ?? 0;
    const all = before?.folders.flatMap((f) => f.notes).reduce((n, x) => n + x.valid_lines, 0) ?? 0;
    expect(valid).toBeLessThan(all);
  });

  it.each([
    ['the view comes back to it', (store: AtlasStore) => store.ensureVault('eng')],
    ['Try again is pressed', (store: AtlasStore) => store.retry()],
  ])('keeps the notes of a vault that failed at a new date when %s', async (_, ask) => {
    const world = makeFixtureWorld(['eng'], 40);
    let fail = true;
    const source = recordingSource((q) => {
      if (q.vault && q.as_of && fail) throw new ApiError(0, 'network', 'Not reached.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    const eng = () => store.getSnapshot().vaults.get('eng');
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = eng();
    expect(before?.loaded).toBe(40);
    await store.setAsOf('2025-01-06');
    await until(() => eng()?.status === 'error' && !eng()?.refreshing);
    // Every state from here on, until the new answer, holds the old notes as what they
    // are: of the day they were listed on, with the failure still said.
    const seen: Array<ReturnType<typeof eng>> = [];
    const stop = store.subscribe(() => seen.push(eng()));
    const asked = source.queries.length;
    ask(store);
    // Asked for once, however often the view comes back meanwhile.
    ask(store);
    await until(() => seen.length > 0 && !eng()?.refreshing);
    expect(source.queries).toHaveLength(asked + 1);
    for (const state of seen) {
      expect(state?.folders).toBe(before?.folders);
      expect(state?.loaded).toBe(40);
      expect(state?.asOf).toBeNull();
      expect(state?.status).toBe('error');
      expect(state?.error?.code).toBe('network');
    }
    stop();
    fail = false;
    ask(store);
    await until(() => eng()?.status === 'ready');
    expect(eng()?.asOf).toBe('2025-01-06');
    expect(eng()?.error).toBeNull();
    expect(eng()?.folders).not.toBe(before?.folders);
    expect(eng()?.loaded).toBe(40);
    // The notes of the new date, which differ from those kept until now.
    const notes = (folders: Iterable<GraphFolder> = []) =>
      [...folders].flatMap((f) => f.notes).sort((a, b) => (a.path < b.path ? -1 : 1));
    const answer = answerFromWorld(world, { vault: 'eng', as_of: '2025-01-06' });
    const fresh = notes(answer.vaults[0]?.folders ?? []);
    expect(notes(eng()?.folders)).toEqual(fresh);
    expect(fresh).not.toEqual(notes(before?.folders));
  });

  it('lists a vault again after its listing was aborted', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let failure: Error | null = new ApiError(0, 'network', 'Not reached.');
    const source = recordingSource((q) => {
      if (q.vault && q.as_of && failure) throw failure;
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    const eng = () => store.getSnapshot().vaults.get('eng');
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    await store.setAsOf('2025-01-06');
    await until(() => eng()?.status === 'error' && !eng()?.refreshing);
    failure = new DOMException('Aborted', 'AbortError');
    const asked = source.queries.length;
    store.retry();
    expect(eng()?.refreshing).toBe(true);
    await until(() => source.queries.length > asked && !eng()?.refreshing);
    expect(eng()?.status).toBe('error');
    expect(eng()?.loaded).toBe(40);
    failure = null;
    store.retry();
    await until(() => eng()?.status === 'ready');
    expect(eng()?.asOf).toBe('2025-01-06');
  });

  it('lists a vault again after a new date left its listing behind', async () => {
    const world = makeFixtureWorld(['eng', 'web'], 40);
    const held: Array<() => void> = [];
    const source = recordingSource(async (q) => {
      if (q.vault && q.as_of === '2025-01-06') throw new ApiError(0, 'network', 'Not reached.');
      if (q.vault && q.as_of === '2025-01-07')
        await new Promise<void>((resolve) => held.push(resolve));
      const answer = answerFromWorld(world, q);
      // The overview of this date is cut, once: it does not name the vault.
      if (!q.vault && q.as_of === '2025-01-08' && !cutOnce) {
        cutOnce = true;
        return { ...answer, cut: true, vaults: answer.vaults.filter((v) => v.id !== 'eng') };
      }
      return answer;
    });
    let cutOnce = false;
    const store = new AtlasStore(source, ['eng', 'web']);
    const eng = () => store.getSnapshot().vaults.get('eng');
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    await store.setAsOf('2025-01-06');
    await until(() => eng()?.status === 'error' && !eng()?.refreshing);
    await store.setAsOf('2025-01-07');
    await until(() => held.length === 1);
    await store.setAsOf('2025-01-08');
    held[0]?.();
    await store.refresh();
    expect(eng()?.status).toBe('error');
    store.ensureVault('eng');
    await until(() => eng()?.status === 'ready');
    expect(eng()?.asOf).toBe('2025-01-08');
  });

  it('keeps the notes drawn when a listing asked for again fails after its first page', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let served = 0;
    const source = recordingSource((q) => {
      // At the new date: nothing at first, then only the first page.
      if (q.vault && q.as_of && (served === 0 || q.cursor !== undefined)) {
        served += 1;
        throw new ApiError(0, 'network', 'Not reached.');
      }
      return answerFromWorld(world, q, q.as_of ? { pageSize: 10 } : {});
    });
    const store = new AtlasStore(source, ['eng']);
    const eng = () => store.getSnapshot().vaults.get('eng');
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = eng();
    expect(before?.loaded).toBe(40);
    await store.setAsOf('2025-01-06');
    await until(() => eng()?.status === 'error' && !eng()?.refreshing);
    const asked = source.queries.length;
    const seen: Array<ReturnType<typeof eng>> = [];
    store.subscribe(() => seen.push(eng()));
    store.retry();
    await until(() => served === 2 && !eng()?.refreshing);
    // The first page came, and the second was refused.
    expect(source.queries.slice(asked).map((q) => q.cursor !== undefined)).toEqual([false, true]);
    expect(seen.length).toBeGreaterThan(0);
    for (const state of seen) {
      expect(state?.folders).toBe(before?.folders);
      expect(state?.asOf).toBeNull();
      expect(state?.status).toBe('error');
      expect(state?.error?.code).toBe('network');
    }
  });

  it('asks again for the folder drawn when its listing failed at a new date', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    const folder =
      world.vaults[0]?.notes.find((n) => n.path.includes('/'))?.path.split('/')[0] ?? '';
    const source = recordingSource((q) => {
      if (q.vault && q.as_of) throw new ApiError(0, 'network', 'Not reached.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    const eng = () => store.getSnapshot().vaults.get('eng');
    await store.load();
    store.loadFolder('eng', folder);
    await settle(store);
    const drawn = eng()?.folders;
    await store.setAsOf('2025-01-06');
    await until(() => eng()?.status === 'error' && !eng()?.refreshing);
    const asked = source.queries.length;
    store.ensureVault('eng');
    await until(() => source.queries.length > asked && !eng()?.refreshing);
    expect(source.queries.slice(asked)).toEqual([{ vault: 'eng', folder, as_of: '2025-01-06' }]);
    expect(eng()?.folders).toBe(drawn);
    expect(eng()?.folder).toBe(folder);
  });

  it('stays within the cap when two vaults that failed part way are listed again at once', async () => {
    const world = makeFixtureWorld(['a', 'b'], 3000);
    let fail = true;
    const source = recordingSource((q) => {
      if (q.cursor && fail) throw new ApiError(0, 'network', 'Not reached.');
      return answerFromWorld(world, q, { pageSize: 300 });
    });
    const store = new AtlasStore(source, ['a', 'b']);
    const held: number[] = [];
    store.subscribe(() => held.push(store.getSnapshot().held));
    await store.load();
    store.ensureVault('a', ['b']);
    store.ensureVault('b', ['a']);
    await settle(store);
    expect(store.getSnapshot().held).toBe(600);
    fail = false;
    store.retry();
    await until(() => [...store.getSnapshot().vaults.values()].every((v) => v.status === 'ready'));
    const s = store.getSnapshot();
    expect(Math.max(...held)).toBe(MEMORY_CAP);
    expect(s.held).toBe(MEMORY_CAP);
    expect([...s.vaults.values()].filter((v) => v.partial)).toHaveLength(1);
    for (const v of s.vaults.values())
      expect(v.folders.reduce((n, f) => n + f.notes.length, 0)).toBe(v.loaded);
  });

  it('starts a listing again from the first page when its cursor expires, and says so', async () => {
    const world = makeFixtureWorld(['eng'], 120);
    let expired = false;
    const source = recordingSource((q) => {
      if (q.cursor !== undefined && !expired) {
        expired = true;
        throw new ApiError(410, 'cursor_expired', 'The cursor expired.');
      }
      return answerFromWorld(world, q, { pageSize: 50 });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const eng = store.getSnapshot().vaults.get('eng');
    expect(eng?.status).toBe('ready');
    expect(eng?.loaded).toBe(world.vaults[0]?.notes.length);
    expect(eng?.notice).toMatch(/listed again from the start/);
  });

  it('keeps the last good map when the overview fails, and tries again', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let fail = false;
    const source = recordingSource((q) => {
      if (fail) throw new ApiError(503, 'internal', 'The server is busy.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    fail = true;
    await store.load();
    const s = store.getSnapshot();
    expect(s.status).toBe('ready');
    expect(s.overview).not.toBeNull();
    expect(s.error?.message).toBe('The server is busy.');
    fail = false;
    store.retry();
    await settle(store);
    expect(store.getSnapshot().error).toBeNull();
  });

  it('says why a vault failed, and loads it on retry', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let fail = true;
    const source = recordingSource((q) => {
      if (q.vault && fail) throw new ApiError(409, 'not_indexed', 'The index is being rebuilt.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.error?.code).toBe('not_indexed');
    fail = false;
    store.retry();
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.status).toBe('ready');
  });
});

describe('a memory that changed under the open map', () => {
  /** A map of two vaults with `eng` drawn, and a source whose world the test can swap. */
  async function drawn() {
    const state = { world: makeFixtureWorld(['eng', 'shared'], 40), fail: false };
    const source = recordingSource((q) => {
      if (state.fail) throw new ApiError(503, 'internal', 'The server is busy.');
      return answerFromWorld(state.world, q);
    });
    const store = new AtlasStore(source, ['eng', 'shared']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    return { state, source, store };
  }
  const notesOf = (store: AtlasStore, id: string) =>
    store.getSnapshot().overview?.vaults.find((v) => v.id === id)?.notes;
  /** Every snapshot the store shows from now on. */
  function watch(store: AtlasStore) {
    const seen: Array<ReturnType<AtlasStore['getSnapshot']>> = [];
    store.subscribe(() => seen.push(store.getSnapshot()));
    return seen;
  }
  /** Until the store has asked `source` for `n` more answers and they have arrived. */
  async function answered(source: ReturnType<typeof recordingSource>, n: number) {
    await until(() => source.queries.length >= n && source.inFlight() === 0);
    await new Promise((r) => setTimeout(r, 5));
  }

  it('reads the overview and the vaults drawn again, and no vault that is not drawn', async () => {
    const { state, source, store } = await drawn();
    const asked = source.queries.length;
    state.world = makeFixtureWorld(['eng', 'shared'], 80);
    await store.refresh();
    await answered(source, asked + 2);
    expect(source.queries.slice(asked)).toEqual([{}, { vault: 'eng' }]);
    const eng = state.world.vaults.find((v) => v.id === 'eng')?.notes.length;
    expect(notesOf(store, 'eng')).toBe(eng);
    expect(store.getSnapshot().vaults.get('eng')).toMatchObject({ status: 'ready', loaded: eng });
    expect(store.getSnapshot().vaults.has('shared')).toBe(false);
  });

  it('never says it is reading: the map and the notes drawn stay until the new ones are whole', async () => {
    const { state, source, store } = await drawn();
    const before = store.getSnapshot();
    const asked = source.queries.length;
    const seen = watch(store);
    state.world = makeFixtureWorld(['eng', 'shared'], 80);
    await store.refresh();
    await answered(source, asked + 2);
    // Two changes, each a whole answer put in place: the overview, then the vault.
    expect(seen).toHaveLength(2);
    for (const s of seen) {
      expect(s.status).toBe('ready');
      expect(s.pendingAsOf).toBeUndefined();
      expect(s.error).toBeNull();
      expect(s.vaults.get('eng')?.status).toBe('ready');
      expect(s.vaults.get('eng')?.refreshing).toBeFalsy();
    }
    expect(seen[0]?.overview).not.toBe(before.overview);
    expect(seen[0]?.vaults.get('eng')).toBe(before.vaults.get('eng'));
    expect(seen[1]?.vaults.get('eng')?.loaded).toBeGreaterThan(
      before.vaults.get('eng')?.loaded ?? 0,
    );
  });

  it('changes nothing at all when the memory is as it was, so the page is not drawn again', async () => {
    const { source, store } = await drawn();
    const before = store.getSnapshot();
    const asked = source.queries.length;
    const seen = watch(store);
    await store.refresh();
    await answered(source, asked + 2);
    expect(source.queries.slice(asked)).toEqual([{}, { vault: 'eng' }]);
    expect(seen).toHaveLength(0);
    expect(store.getSnapshot()).toBe(before);
  });

  it('changes nothing when the overview cannot be read', async () => {
    const { state, source, store } = await drawn();
    const before = store.getSnapshot();
    const seen = watch(store);
    state.fail = true;
    await store.refresh();
    expect(seen).toHaveLength(0);
    expect(store.getSnapshot()).toBe(before);
    // The next change asks again.
    state.fail = false;
    state.world = makeFixtureWorld(['eng', 'shared'], 80);
    const asked = source.queries.length;
    await store.refresh();
    await answered(source, asked + 2);
    expect(notesOf(store, 'eng')).not.toBe(before.overview?.vaults[0]?.notes);
  });

  it('changes nothing when a vault’s new listing fails, and lists it at the next change', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let fail = false;
    const source = recordingSource((q) => {
      if (q.vault && fail) throw new ApiError(503, 'internal', 'The server is busy.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = store.getSnapshot();
    const seen = watch(store);
    fail = true;
    let asked = source.queries.length;
    await store.refresh();
    await answered(source, asked + 2);
    expect(seen).toHaveLength(0);
    expect(store.getSnapshot()).toBe(before);
    fail = false;
    asked = source.queries.length;
    await store.refresh();
    await answered(source, asked + 2);
    expect(source.queries.slice(asked)).toEqual([{}, { vault: 'eng' }]);
  });

  it('asks nothing while there is no map, a date on its way, or a failure shown', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let fail = false;
    const source = recordingSource((q) => {
      if (fail) throw new ApiError(503, 'internal', 'The server is busy.');
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['eng']);
    await store.refresh();
    expect(source.queries).toHaveLength(0);

    await store.load();
    const date = store.setAsOf('2025-01-06');
    const asked = source.queries.length;
    await store.refresh();
    expect(source.queries).toHaveLength(asked);
    await date;
    // The date shown is the one read again.
    await store.refresh();
    expect(source.queries.at(-1)).toEqual({ as_of: '2025-01-06' });

    fail = true;
    await store.load();
    expect(store.getSnapshot().error).not.toBeNull();
    const failed = source.queries.length;
    fail = false;
    await store.refresh();
    expect(source.queries).toHaveLength(failed);
  });

  it('reads the overview once at a time, and a vault once at a time', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let release: (() => void) | undefined;
    let hold = false;
    const source = recordingSource((q) => {
      if (!q.vault || !hold) return answerFromWorld(world, q);
      return new Promise<Graph>((resolve) => {
        release = () => resolve(answerFromWorld(world, q));
      });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const asked = source.queries.length;
    await Promise.all([store.refresh(), store.refresh()]);
    await answered(source, asked + 2);
    expect(source.queries.slice(asked)).toEqual([{}, { vault: 'eng' }]);

    // A listing a refresh started is not started again while it runs.
    hold = true;
    const held = source.queries.length;
    await store.refresh();
    await until(() => !!release);
    await store.refresh();
    expect(source.queries.slice(held)).toEqual([{}, { vault: 'eng' }, {}]);
    release?.();
    await answered(source, held + 3);
    hold = false;
    const after = source.queries.length;
    await store.refresh();
    await answered(source, after + 2);
    expect(source.queries.slice(after)).toEqual([{}, { vault: 'eng' }]);
  });

  it('says nothing when its listing of a vault had to start over', async () => {
    const world = makeFixtureWorld(['eng'], 120);
    let expire = false;
    const source = recordingSource((q) => {
      if (q.cursor !== undefined && expire) {
        expire = false;
        throw new ApiError(410, 'cursor_expired', 'The cursor expired.');
      }
      return answerFromWorld(world, q, { pageSize: 50 });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = store.getSnapshot();
    expect(before.vaults.get('eng')?.notice).toBeNull();
    const seen = watch(store);
    expire = true;
    const asked = source.queries.length;
    await store.refresh();
    await until(() => !expire && source.inFlight() === 0 && source.queries.length > asked + 3);
    await new Promise((r) => setTimeout(r, 5));
    // Listed twice over, and the same notes: nothing on the page changed, no notice.
    expect(seen).toHaveLength(0);
    expect(store.getSnapshot()).toBe(before);
  });

  it('rests every reading for the time a refused refresh asks for', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let refuse: 'overview' | 'vault' | undefined;
    const source = recordingSource((q) => {
      const vault = q.vault !== undefined;
      if ((refuse === 'vault' && vault) || (refuse === 'overview' && !vault)) {
        refuse = undefined;
        throw new ApiError(429, 'refused', 'Later.', undefined, undefined, 1);
      }
      return answerFromWorld(world, q, { pageSize: 50 });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    const before = store.getSnapshot();
    for (const part of ['overview', 'vault'] as const) {
      const readings = vi.fn();
      const stop = subscribeMemoryReadings(readings);
      const from = Date.now();
      refuse = part;
      await store.refresh();
      await until(() => refuse === undefined && source.inFlight() === 0);
      await new Promise((r) => setTimeout(r, 5));
      // Nothing is shown of it, and the next reading waits the second asked for.
      expect(store.getSnapshot()).toBe(before);
      publishMemoryChange('look');
      await vi.waitFor(
        () => {
          expect(readings).toHaveBeenCalled();
        },
        { timeout: 3000, interval: 10 },
      );
      expect(Date.now() - from).toBeGreaterThanOrEqual(1000);
      stop();
    }
  });

  it('leaves a listing under way alone', async () => {
    const world = makeFixtureWorld(['eng'], 40);
    let release: (() => void) | undefined;
    const source = recordingSource((q) => {
      if (!q.vault) return answerFromWorld(world, q);
      return new Promise<Graph>((resolve) => {
        release = () => resolve(answerFromWorld(world, q));
      });
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await until(() => !!release);
    await store.refresh();
    expect(source.queries.filter((q) => q.vault === 'eng')).toHaveLength(1);
    release?.();
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.status).toBe('ready');
  });
});

describe('when the server asks for time', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('holds back every request not yet sent until Retry-After passes, and retries nothing itself', async () => {
    vi.useFakeTimers();
    const ids = ['a', 'b', 'c', 'd', 'e', 'f'];
    const world = makeFixtureWorld(ids, 60);
    let refusedAt: number | undefined;
    const sentAt: number[] = [];
    const source = recordingSource((q) => {
      if (q.vault === 'a' && refusedAt === undefined) {
        refusedAt = Date.now();
        throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 3);
      }
      sentAt.push(Date.now());
      return answerFromWorld(world, q, { pageSize: 5 });
    });
    const store = new AtlasStore(source, ids);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    // 'a' is asked for first and refused; 'e' and 'f' are by then queued for a slot,
    // and the others' next pages are asked for later: all of them wait.
    for (const id of ids) store.ensureVault(id, ids);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(refusedAt).toBeDefined();
    const from = refusedAt ?? 0;
    const early = sentAt.filter((t) => t > from && t < from + 3_000);
    expect(early).toEqual([]);
    expect(sentAt.some((t) => t >= from + 3_000)).toBe(true);
    const vaults = store.getSnapshot().vaults;
    for (const id of ids.slice(1)) expect(vaults.get(id)?.status).toBe('ready');
    // The refused vault waits for the person's Try again.
    expect(vaults.get('a')?.status).toBe('error');
    expect(vaults.get('a')?.error?.retryAfter).toBe(3);
    expect(source.queries.filter((q) => q.vault === 'a')).toHaveLength(1);
    store.retry();
    await vi.advanceTimersByTimeAsync(200);
    expect(store.getSnapshot().vaults.get('a')?.status).toBe('ready');
  });

  it('never offers Try again before the store would send it: a longer wait applies to every refusal shown', async () => {
    vi.useFakeTimers();
    const world = makeFixtureWorld(['a', 'b'], 20);
    const waits: Record<string, number> = { a: 3, b: 60 };
    const source = recordingSource((q) => {
      const wait = q.vault === undefined ? undefined : waits[q.vault];
      if (wait !== undefined) {
        throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, wait);
      }
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['a', 'b']);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    store.ensureVault('a', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(5);
    expect(store.getSnapshot().vaults.get('a')?.error?.retryAfter).toBe(3);
    store.ensureVault('b', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(3_100);
    const vaults = store.getSnapshot().vaults;
    expect(vaults.get('b')?.error?.retryAfter).toBe(60);
    expect(vaults.get('a')?.error?.retryAfter).toBeGreaterThanOrEqual(59);
    expect(vaults.get('a')?.error?.message).toBe('Too many requests.');
    store.dispose();
  });

  it('lengthens a wait already counting when a later refusal of the same length ends after it', async () => {
    vi.useFakeTimers();
    const world = makeFixtureWorld(['a', 'b'], 20);
    const source = recordingSource((q) => {
      if (q.vault !== undefined) {
        throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 10);
      }
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['a', 'b']);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    store.ensureVault('a', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(5);
    const first = store.getSnapshot().vaults.get('a')?.error;
    expect(first?.retryAfter).toBe(10);
    // Two seconds into a's wait, b is refused for ten seconds more: a now waits 10 from here.
    await vi.advanceTimersByTimeAsync(2_000);
    store.ensureVault('b', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(10_005);
    const vaults = store.getSnapshot().vaults;
    expect(vaults.get('b')?.error?.retryAfter).toBe(10);
    expect(vaults.get('a')?.error).not.toBe(first);
    expect(vaults.get('a')?.error?.retryAfter).toBe(10);
    store.dispose();
  });

  it('drops, unsent, the requests of a date left while waiting', async () => {
    vi.useFakeTimers();
    const ids = ['a', 'b', 'c', 'd', 'e', 'f'];
    const world = makeFixtureWorld(ids, 60);
    let refusedAt: number | undefined;
    const sent: Array<{ at: number; query: GraphQuery }> = [];
    const source = recordingSource((q) => {
      if (q.vault === 'a' && refusedAt === undefined) {
        refusedAt = Date.now();
        throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 3);
      }
      sent.push({ at: Date.now(), query: q });
      return answerFromWorld(world, q, { pageSize: 5 });
    });
    const store = new AtlasStore(source, ids);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    for (const id of ids) store.ensureVault(id, ids);
    await vi.advanceTimersByTimeAsync(50);
    expect(refusedAt).toBeDefined();
    void store.load(world.ticks[0] ?? null);
    await vi.advanceTimersByTimeAsync(5_000);
    const after = sent.filter(({ at }) => at >= (refusedAt ?? 0) + 3_000);
    // Once the wait is over, only the new date is asked for, the overview first.
    expect(after.length).toBeGreaterThan(0);
    expect(after.every(({ query }) => query.as_of !== undefined)).toBe(true);
    expect(after[0]?.query.vault).toBeUndefined();
    store.dispose();
  });

  it('asks for a refused vault again only on Try again, not when the view comes back to it', async () => {
    vi.useFakeTimers();
    const world = makeFixtureWorld(['a'], 20);
    let refuse = true;
    const source = recordingSource((q) => {
      if (q.vault === 'a' && refuse) {
        throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 2);
      }
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['a']);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    store.ensureVault('a');
    await vi.advanceTimersByTimeAsync(5);
    const refused = store.getSnapshot().vaults.get('a');
    expect(refused?.status).toBe('error');
    refuse = false;
    store.ensureVault('a');
    await vi.advanceTimersByTimeAsync(3_000);
    store.ensureVault('a');
    await vi.advanceTimersByTimeAsync(100);
    expect(source.queries.filter((q) => q.vault === 'a')).toHaveLength(1);
    expect(store.getSnapshot().vaults.get('a')).toBe(refused);
    store.retry();
    await vi.advanceTimersByTimeAsync(100);
    expect(store.getSnapshot().vaults.get('a')?.status).toBe('ready');
  });

  it('stops waiting when the store is stopped', async () => {
    vi.useFakeTimers();
    const world = makeFixtureWorld(['a', 'b'], 20);
    let refused = false;
    const source = recordingSource((q) => {
      if (q.vault === 'a' && !refused) {
        refused = true;
        throw new ApiError(503, 'internal', 'Busy.', undefined, undefined, 60);
      }
      return answerFromWorld(world, q);
    });
    const store = new AtlasStore(source, ['a', 'b']);
    const loading = store.load();
    await vi.advanceTimersByTimeAsync(5);
    await loading;
    store.ensureVault('a', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(5);
    store.ensureVault('b', ['a', 'b']);
    await vi.advanceTimersByTimeAsync(5);
    const asked = source.queries.length;
    store.dispose();
    await vi.advanceTimersByTimeAsync(61_000);
    expect(source.queries.length).toBe(asked);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('folders past the cap', () => {
  it("names every folder of a vault too big to hold, from its first page's index", async () => {
    const world = makeFixtureWorld(['huge'], 2600);
    const notes = world.vaults[0]?.notes ?? [];
    const expected = new Map<string, number>();
    for (const n of notes) {
      const top = n.path.includes('/') ? (n.path.split('/')[0] ?? '') : '';
      expected.set(top, (expected.get(top) ?? 0) + 1);
    }
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 500 }));
    const store = new AtlasStore(source, ['huge']);
    await store.load();
    store.ensureVault('huge');
    await settle(store);
    const huge = store.getSnapshot().vaults.get('huge');
    expect(huge?.partial).toBe(true);
    const index = new Map((huge?.folderIndex ?? []).map((f) => [f.path, f.notes]));
    expect(index).toEqual(expected);
    // Some folder has notes the cap kept out entirely, and the index still names it.
    const held = new Set(huge?.folders.map((f) => f.path));
    const past = [...index.keys()].filter((path) => path !== '' && !held.has(path));
    expect(past.length).toBeGreaterThan(0);

    // Listing one folder keeps the whole index, so every other folder stays named.
    const folder = past[0] ?? '';
    store.loadFolder('huge', folder);
    await settle(store);
    const narrowed = store.getSnapshot().vaults.get('huge');
    expect(narrowed?.folder).toBe(folder);
    expect(narrowed?.folders.map((f) => f.path)).toEqual([folder]);
    expect(narrowed?.loaded).toBe(expected.get(folder));
    expect(new Map((narrowed?.folderIndex ?? []).map((f) => [f.path, f.notes]))).toEqual(expected);
  });

  it('keeps the index of the first page when later pages carry none', async () => {
    const world = makeFixtureWorld(['eng'], 300);
    const source = recordingSource((q) => answerFromWorld(world, q, { pageSize: 40 }));
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(source.queries.filter((q) => q.vault === 'eng').length).toBeGreaterThan(1);
    const index = store.getSnapshot().vaults.get('eng')?.folderIndex ?? [];
    expect(index.reduce((n, f) => n + f.notes, 0)).toBe(300);
  });

  it('has no index from a server that does not send one', async () => {
    const world = makeFixtureWorld(['eng'], 30);
    const source = recordingSource((q) => {
      const answer = answerFromWorld(world, q);
      for (const v of answer.vaults) delete v.folder_index;
      return answer;
    });
    const store = new AtlasStore(source, ['eng']);
    await store.load();
    store.ensureVault('eng');
    await settle(store);
    expect(store.getSnapshot().vaults.get('eng')?.folderIndex).toBeNull();
  });
});

describe('the scrubber’s ticks', () => {
  // As the server answers: at a past date, only the dates of the lines valid then.
  const ALL = ['2026-11-01', '2026-11-15', '2026-12-01', '2026-12-10'];
  const graphAt = (query: GraphQuery): Graph => ({
    vaults: [{ id: 'eng', notes: 3 }],
    reefs: [],
    edges: [],
    ticks: query.as_of === undefined ? ALL : ALL.filter((t) => t <= (query.as_of ?? '')),
    more: false,
    ...(query.as_of === undefined
      ? {}
      : { resolved: { input: query.as_of, date: query.as_of.slice(0, 10) } }),
  });

  it('keeps every date of the overview at Now while a past date is shown', async () => {
    const source = recordingSource(graphAt);
    const store = new AtlasStore(source, ['eng']);
    await store.load(null);
    await store.setAsOf('2026-11-01');
    await settle(store);
    expect(store.getSnapshot().asOf).toBe('2026-11-01');
    // One tick either way still steps through history (spec 6).
    expect(store.getSnapshot().overview?.ticks).toEqual(ALL);
    expect(source.queries).toEqual([{}, { as_of: '2026-11-01' }]);
  });

  it('opened at a past date, asks for the dates at Now once', async () => {
    const source = recordingSource(graphAt);
    const store = new AtlasStore(source, ['eng']);
    await store.load('2026-11-15');
    await until(() => store.getSnapshot().overview?.ticks.length === ALL.length);
    expect(store.getSnapshot().overview?.ticks).toEqual(ALL);
    await store.setAsOf('2026-11-01');
    await settle(store);
    expect(store.getSnapshot().overview?.ticks).toEqual(ALL);
    expect(source.queries).toEqual([{ as_of: '2026-11-15' }, {}, { as_of: '2026-11-01' }]);
  });
});

describe('the graph source', () => {
  it('asks GET /api/graph through the client', async () => {
    const empty: Graph = { vaults: [], reefs: [], edges: [], ticks: [], more: false };
    const client = fakeClient({ graph: empty });
    expect(await sourceFor(client).graph({ as_of: '2026-01-01' })).toEqual(empty);
    expect(client.calls).toEqual([{ tool: 'graph', args: { as_of: '2026-01-01' } }]);
  });

  it('answers the sample over the given vaults only', async () => {
    const graph = await sampleSource(['eng', 'shared'], { notes: 50 }).graph({});
    expect(graph.vaults.map((v) => v.id)).toEqual(['eng', 'shared']);
    expect(graph.edges).toEqual([]);
  });

  it('reads an as_of as a day or an RFC 3339 time, and nothing else', () => {
    expect(asOfDay('2026-06-01')).toBe('2026-06-01');
    expect(asOfDay('2026-06-01T10:00:00Z')).toBe('2026-06-01');
    expect(asOfDay('2026-06-01T10:00:00+02:00')).toBe('2026-06-01');
    // A time is the UTC day it falls on, as GET /api/graph reads it.
    expect(asOfDay('2026-03-01T23:30:00-02:00')).toBe('2026-03-02');
    expect(asOfDay('2026-03-02T00:30:00+02:00')).toBe('2026-03-01');
    expect(asOfDay('2026-03-01t23:30z')).toBe('2026-03-01');
    expect(asOfDay('2026-02-30')).toBeNull();
    expect(asOfDay('main')).toBeNull();
    expect(asOfDay('3c9d0e1f2a')).toBeNull();
  });
});
