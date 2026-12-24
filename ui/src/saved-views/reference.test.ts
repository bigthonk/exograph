import { expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import { NO_CODE } from '../atlas/code/place';
import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { NO_FILTERS, topFolder } from '../atlas/model';
import { graphClient } from '../atlas/test-helpers';
import { SESSION } from '../test/fixtures';
import { reference, resolveView, type View } from './reference';

const world = makeFixtureWorld(SESSION.vaults.read, 30);
const target = world.vaults[0]?.notes.at(-1);
const pin = world.vaults[1]?.notes[1];
if (!target || !pin) throw new Error('Missing fixtures');
target.categories = ['private category'];
const focus = { vault: target.vault, path: target.path };
const other = { vault: pin.vault, path: pin.path };
const session = { ...SESSION, mode: 'hosted' as const };
const view: View = {
  loc: {
    vault: focus.vault,
    folder: topFolder(focus.path),
    note: focus.path,
    line: '0123456789ab',
    decision: null,
    compare: null,
    source: null,
    asOf: '2026-12-10T00:00:00Z',
    live: true,
    ...NO_CODE,
  },
  filters: {
    hiddenVaults: new Set(['shared']),
    folder: topFolder(focus.path),
    kinds: new Set(['ai']),
    categories: new Set(target.categories),
    prov: new Set(['inferred', 'stated']),
    drifted: true,
    superseded: true,
  },
  pins: [focus, other],
  centre: focus,
};
const encode = () => reference(view, 'hosted', [focus.vault]);
const signal = new AbortController().signal;
const tools = {
  read: { lines: [{ loc: { vault: focus.vault, note: focus.path, line_id: view.loc.line } }] },
};

it('atlas-return-2 reconstructs all facets and a paged note from the reader’s graph', async () => {
  const fragment = await encode();
  for (const label of [
    focus.path,
    other.path,
    'private category',
    target.title,
    'shared',
    'eng',
    'person:alice',
    '0123456789ab',
  ]) {
    expect(decodeURIComponent(fragment.replaceAll('+', ' '))).not.toContain(label);
  }
  expect(new URLSearchParams(await encode()).get('line')).not.toBe(
    new URLSearchParams(fragment).get('line'),
  );
  const api = graphClient({ world, session, pageSize: 2, tools });
  expect(await resolveView(fragment, api, session, signal)).toEqual({ ...view, missing: false });
  expect(api.graphCalls.some((q) => !!q.cursor)).toBe(true);
});

it('drops a removed note without dropping other pins or substituting a different note', async () => {
  const remaining = {
    ...world,
    vaults: world.vaults.map((v) => ({ ...v, notes: v.notes.filter((n) => n !== target) })),
  };
  const api = graphClient({ world: remaining, session });
  const result = await resolveView(await encode(), api, session, signal);
  expect(result.missing).toBe(true);
  expect(result.loc.note).toBeNull();
  expect(result.loc.line).toBeNull();
  expect(result.centre).toBeNull();
  expect(result.pins).toEqual([other]);
});

it('never asks for a vault outside current reach, even when the overview still lists it', async () => {
  const reader = { ...session, vaults: { read: ['shared'], write: [] } };
  const api = graphClient({ world, session: reader });
  const result = await resolveView(await encode(), api, reader, signal);
  expect(result.loc.vault).toBeNull();
  expect(result.pins).toEqual([other]);
  expect(result.filters.categories.size).toBe(0);
  expect(result.missing).toBe(true);
  expect(api.graphCalls.some((q) => q.vault === focus.vault)).toBe(false);
});

it('discards partial results if a vault is refused during pagination', async () => {
  const api = graphClient({
    session,
    answer: (q) => {
      if (q.vault === focus.vault && q.cursor) throw new ApiError(404, 'not_found', 'Unavailable');
      return answerFromWorld(world, q, { pageSize: 1 });
    },
  });
  const result = await resolveView(await encode(), api, session, signal);
  expect(result.loc.vault).toBeNull();
  expect(result.filters.folder).toBeNull();
  expect(result.pins).toEqual([other]);
  expect(result.missing).toBe(true);
});

it('rejects corrupt, cross-origin and cross-mode references before any graph request', async () => {
  const fragment = await encode();
  const api = graphClient({ world, session });
  for (const bad of [fragment.replace('as_of=', 'as_of=private'), 'view=1', 'x'.repeat(8193)]) {
    await expect(resolveView(bad, api, session, signal)).rejects.toThrow('Invalid view');
  }
  await expect(
    resolveView(fragment.replace('server=', 'server=wrong'), api, session, signal),
  ).rejects.toThrow('Different server');
  await expect(resolveView(fragment, api, SESSION, signal)).rejects.toThrow('Different server');
  vi.stubGlobal('window', { location: { origin: 'https://other.example' } });
  try {
    await expect(resolveView(fragment, api, session, signal)).rejects.toThrow('Different server');
  } finally {
    vi.unstubAllGlobals();
  }
  expect(api.graphCalls).toEqual([]);
});

it('discards stale pages and restarts once after cursor expiry', async () => {
  let expired = false;
  const api = graphClient({
    session,
    tools,
    answer: (q) => {
      if (!expired && q.cursor) {
        expired = true;
        throw new ApiError(410, 'cursor_expired', 'Changed');
      }
      return answerFromWorld(world, q, { pageSize: 2 });
    },
  });
  expect(await resolveView(await encode(), api, session, signal)).toEqual({
    ...view,
    missing: false,
  });
  expect(api.graphCalls.filter((q) => !q.vault)).toHaveLength(2);
});

it('bounds a missing selection while leaving room for another vault and deduplicating pins', async () => {
  const api = graphClient({
    session,
    answer: (q) => {
      const page = answerFromWorld(world, {}, {});
      if (!q.vault) return page;
      if (q.vault === other.vault) return answerFromWorld(world, q);
      return { ...page, more: true, cursor: (q.cursor ?? '') + 'x' };
    },
  });
  const params = new URLSearchParams(await encode());
  params.append('pin', params.getAll('pin')[1] ?? '');
  const result = await resolveView(params.toString(), api, session, signal);
  expect(result.missing).toBe(true);
  expect(result.pins).toEqual([other]);
  expect(api.graphCalls).toHaveLength(65);
});

it('keeps unrelated address fields and free-form text out of a reference', async () => {
  const fragment = await reference(
    {
      ...view,
      filters: NO_FILTERS,
      loc: { ...view.loc, line: 'private label', asOf: 'private label' },
    },
    'hosted',
    [],
  );
  expect(new URLSearchParams(fragment).has('line')).toBe(false);
  expect(new URLSearchParams(fragment).has('as_of')).toBe(false);
});

it('keeps a category selected on a day before its first line', async () => {
  const early = { ...view, loc: { ...view.loc, asOf: '2000-01-01', line: null } };
  const fragment = await reference(early, 'hosted', [focus.vault]);
  const api = graphClient({ world, session });
  const restored = await resolveView(fragment, api, session, signal);
  expect(restored.filters.categories).toEqual(early.filters.categories);
  expect(restored.loc.asOf).toBe(early.loc.asOf);
});

it('keeps the note and drops only an unavailable decision line', async () => {
  const api = graphClient({ world, session, tools: { read: { lines: [] } } });
  const result = await resolveView(await encode(), api, session, signal);
  expect(result.loc).toEqual({ ...view.loc, line: null });
  expect(result.missing).toBe(true);
});
