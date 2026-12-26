import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { AtlasSnapshot, VaultState } from '../data';
import { buildScene, buildWorld, NO_FILTERS } from '../model';
import { destinationOf, firstMemoryOf, hidesEveryNote, onlyNoteOf, stageOf } from './stage';
import { FAILURES, SESSION } from './testing';

const at = (notes: Record<string, number>, more: Partial<AtlasSnapshot> = {}): AtlasSnapshot => ({
  status: 'ready',
  overview: {
    vaults: Object.entries(notes).map(([id, count]) => ({ id, notes: count })),
    reefs: [],
    ticks: [],
    resolved: null,
    cut: false,
  },
  error: null,
  asOf: null,
  pendingAsOf: undefined,
  asOfError: null,
  vaults: new Map(),
  drawn: [],
  held: 0,
  notDrawn: 0,
  ...more,
});
const none = at({ org: 0, 'person/alice': 0 });
const some = at({ org: 0, 'person/alice': 2 });
const unread = { ...none, status: 'loading', overview: null } as const;
const write = { vault: 'person/alice', note: 'a.md' };

const stage = (
  snapshot: AtlasSnapshot,
  more: Partial<Parameters<typeof stageOf>[0]> = {},
): unknown =>
  stageOf({
    readable: ['org', 'person/alice'],
    snapshot,
    filteredOut: false,
    write: null,
    ...more,
  });

describe('stageOf', () => {
  it('says empty only when the server answered, at Now, that no vault has a note', () => {
    expect(stage(none)).toEqual({ kind: 'empty', cut: false });
    expect(stage(unread)).toEqual({ kind: 'loading', indexing: false });
    // Reading the same map again keeps what is said; another date is another map.
    expect(stage({ ...none, pendingAsOf: null })).toEqual({ kind: 'empty', cut: false });
    expect(stage({ ...none, pendingAsOf: '2026-01-01' })).toMatchObject({ kind: 'loading' });
    expect(stage({ ...none, asOf: '2026-01-01' })).toEqual({ kind: 'filtered', by: 'date' });
    expect(stage(some)).toEqual({ kind: 'shown' });
  });

  it('does not take a map the server cut for a whole one', () => {
    const { overview } = none;
    if (!overview) throw new Error('no overview');
    expect(stage({ ...none, overview: { ...overview, cut: true } })).toEqual({
      kind: 'empty',
      cut: true,
    });
  });

  it.each([
    ['offline', 'disconnected'],
    ['denied', 'denied'],
    ['busy', 'failed'],
    ['starting', 'loading'],
  ] as const)('tells %s from empty, before and after an empty map, as %s', (failure, kind) => {
    const error = FAILURES[failure];
    expect(stage({ ...unread, status: 'error', error })).toMatchObject({ kind });
    expect(stage({ ...none, error })).toMatchObject({ kind });
    // While Try again is on its way, too.
    expect(stage({ ...unread, error, pendingAsOf: null })).toMatchObject({ kind });
    // A map with notes stays: the page has a banner for this.
    expect(stage({ ...some, error })).toEqual({ kind: 'shown' });
  });

  it('takes a refusal by its status, and a vault out of reach, for denied', () => {
    const denied = (status: number, code: 'refused' | 'not_found') =>
      stage({ ...none, error: new ApiError(status, code, 'No.') });
    expect(denied(401, 'refused')).toMatchObject({ kind: 'denied' });
    expect(denied(404, 'not_found')).toMatchObject({ kind: 'denied' });
    // A server that asks for time words it `refused` as well.
    expect(denied(429, 'refused')).toMatchObject({ kind: 'failed' });
    expect(stage(none, { readable: [] })).toEqual({ kind: 'denied', error: null });
    expect(stage({ ...none, error: FAILURES.offline }, { readable: [] })).toEqual({
      kind: 'disconnected',
      error: FAILURES.offline,
    });
  });

  it('does not say empty while a vault’s own listing failed', () => {
    const vault = { status: 'error', error: FAILURES.offline } as VaultState;
    expect(stage({ ...none, vaults: new Map([['org', vault]]) })).toMatchObject({
      kind: 'disconnected',
    });
  });

  it('puts a seen write before empty, and after everything that hides the map', () => {
    expect(stage(none, { write })).toEqual({ kind: 'first-write', write });
    expect(stage({ ...none, error: FAILURES.offline }, { write })).toMatchObject({
      kind: 'disconnected',
    });
    expect(stage({ ...none, asOf: '2026-01-01' }, { write })).toMatchObject({ kind: 'filtered' });
    expect(stage(some, { write })).toEqual({ kind: 'shown' });
  });

  it('names filters before an empty map, and a write or a failure before the filters', () => {
    expect(stage(some, { filteredOut: true })).toEqual({ kind: 'filtered', by: 'filters' });
    expect(stage(none, { filteredOut: true })).toEqual({ kind: 'filtered', by: 'filters' });
    const write = { vault: 'org', note: 'a.md' };
    expect(stage(none, { filteredOut: true, write })).toEqual({ kind: 'first-write', write });
    const error = new ApiError(500, 'internal', 'Broken');
    expect(stage({ ...none, error }, { filteredOut: true })).toEqual({ kind: 'failed', error });
  });

  it('believes a listing that is ahead of the overview', () => {
    expect(stage({ ...none, held: 1 })).toEqual({ kind: 'shown' });
  });
});

describe('hidesEveryNote', () => {
  const scene = (paths: string[]) =>
    buildScene(buildWorld([{ id: 'org', notes: paths.length }], []), [
      {
        id: 'org',
        sources: [],
        edges: [],
        folders: [
          {
            path: '',
            notes: paths.map((path, i) => ({
              vault: 'org',
              path,
              title: path,
              lines: 1,
              valid_lines: 1,
              prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
              kinds: { human: 1, ai: 0 },
              categories: ['fact'],
              superseded: 0,
              drifted: i,
              anchored: false,
              cites: false,
            })),
          },
        ],
      },
    ]);
  const drifted = { ...NO_FILTERS, drifted: true };

  it('is true only when a filter is on and no note passes it', () => {
    expect(hidesEveryNote(scene(['a.md']), drifted, null)).toBe(true);
    expect(hidesEveryNote(scene(['a.md', 'b.md']), drifted, null)).toBe(false);
    expect(hidesEveryNote(scene(['a.md']), NO_FILTERS, null)).toBe(false);
    expect(hidesEveryNote(scene([]), drifted, null)).toBe(false);
  });
});

describe('where the first memory goes and is', () => {
  it('names the default vault of the session, or none', () => {
    expect(destinationOf(SESSION)).toBe('person/alice');
    expect(destinationOf({ ...SESSION, vaults: { read: ['org'], write: [] } })).toBeNull();
  });

  it('gives the note only when its vault has one, else the one vault that does', () => {
    expect(firstMemoryOf(some, write)).toBe(write);
    expect(firstMemoryOf(some, { vault: 'org', note: 'b.md' })).toEqual({ vault: 'person/alice' });
    expect(firstMemoryOf(some, null)).toEqual({ vault: 'person/alice' });
    expect(firstMemoryOf(at({ org: 1, 'person/alice': 1 }), null)).toBeNull();
  });

  it('finds it in a listing that is ahead of the overview', () => {
    const listed = { status: 'ready', loaded: 1 } as VaultState;
    const ahead = { ...none, held: 1, vaults: new Map([['person/alice', listed]]) };
    expect(firstMemoryOf(ahead, write)).toBe(write);
    expect(firstMemoryOf(ahead, null)).toEqual({ vault: 'person/alice' });
  });

  it('knows the only note on the map, at Now and from a whole listing', () => {
    const listed = (more: Partial<VaultState> = {}) => {
      const folders = [{ path: '', notes: [{ path: 'a.md' }] }];
      const whole = { status: 'ready', loaded: 1, total: 1, partial: false, cut: false };
      return new Map([['person/alice', { ...whole, folders, ...more } as unknown as VaultState]]);
    };
    // The listing is ahead of the overview, or level with it.
    expect(onlyNoteOf({ ...none, vaults: listed() })).toEqual(write);
    const one = at({ org: 0, 'person/alice': 1 }, { vaults: listed() });
    expect(onlyNoteOf(one)).toEqual(write);
    // Counted, and not listed yet.
    expect(onlyNoteOf({ ...one, vaults: new Map() })).toEqual({ vault: 'person/alice' });
    const before = listed({ loaded: 0, total: 0, folders: [] });
    expect(onlyNoteOf({ ...one, vaults: before })).toEqual({ vault: 'person/alice' });
    // None, two, and another day, or one that is asked for.
    expect(onlyNoteOf(none)).toBeNull();
    expect(onlyNoteOf(at({ 'person/alice': 2 }, { vaults: listed() }))).toBeNull();
    expect(onlyNoteOf(at({ org: 1, 'person/alice': 1 }, { vaults: listed() }))).toBeNull();
    expect(onlyNoteOf({ ...one, asOf: '2026-01-01' })).toBeNull();
    expect(onlyNoteOf({ ...one, pendingAsOf: '2026-01-01' })).toBeNull();
    // One that is listed, of more, here or in another vault.
    for (const more of [{ loaded: 2 }, { total: 2 }, { cut: true }, { partial: true }]) {
      expect(onlyNoteOf({ ...none, vaults: listed(more) })).toBeNull();
    }
    for (const more of [{ total: 1 }, { cut: true }]) {
      const [org] = listed({ loaded: 0, total: 0, folders: [], ...more }).values();
      if (!org) throw new Error('no listing');
      expect(onlyNoteOf({ ...one, vaults: new Map([...listed(), ['org', org]]) })).toBeNull();
    }
    expect(
      onlyNoteOf({ ...one, overview: one.overview && { ...one.overview, cut: true } }),
    ).toBeNull();
  });
});
