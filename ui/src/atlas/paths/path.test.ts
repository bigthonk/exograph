import { expect, it, vi } from 'vitest';

import { AtlasStore } from '../data';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { noteKey } from '../layout';
import { buildScene, buildWorld, NO_FILTERS } from '../model';
import type { GraphEdge } from '../types';
import { findPath, MAX_EDGES, MAX_HOPS, MAX_SOURCES, pathGraph } from './path';

const at = (note: string, vault = 'eng') => ({ vault, note });
const key = (path: string, vault = 'eng') => noteKey(vault, path);
const link = (a: string, b: string): GraphEdge => ({
  kind: 'relation',
  name: 'depends_on',
  from: at(a),
  to: at(b),
});

async function listed(edges: GraphEdge[], sourceCount = 1) {
  const world = makeFixtureWorld(['eng', 'shared'], 80);
  for (const vault of world.vaults) {
    vault.notes.forEach((note, i) => {
      note.path = String(i);
      note.born = 0;
    });
    vault.sources = Array.from({ length: sourceCount }, (_, i) => ({
      path: `sources/${i}`,
      title: 'Plan',
      born: 0,
    }));
  }
  world.edges = edges;
  const store = new AtlasStore(
    { graph: (query) => Promise.resolve(answerFromWorld(world, query)) },
    ['eng', 'shared'],
  );
  await store.load();
  store.ensureVault('eng');
  store.ensureVault('shared');
  await vi.waitFor(() => expect(store.getSnapshot().drawn).toHaveLength(2), { interval: 1 });
  const snapshot = store.getSnapshot();
  const { overview } = snapshot;
  const eng = snapshot.vaults.get('eng');
  const shared = snapshot.vaults.get('shared');
  if (!overview || !eng || !shared) throw new Error('Missing test vaults');
  const scene = buildScene(buildWorld(overview.vaults, []), snapshot.drawn);
  return {
    scene,
    snapshot,
    overview,
    eng,
    shared,
    graph: pathGraph(scene, snapshot, NO_FILTERS, 'eng'),
  };
}

it('follows a direct typed link across vaults even with identical note paths', async () => {
  const { graph } = await listed([{ ...link('0', '0'), to: at('0', 'shared') }]);
  expect(findPath(graph, key('0'), key('0', 'shared')).steps).toEqual([
    { key: key('0', 'shared'), reverse: false, kind: 'relation', name: 'depends_on' },
  ]);
});

it('distinguishes a listed empty vault from missing coverage and a source-only vault', async () => {
  const { scene, snapshot, overview, shared } = await listed([]);
  const overviewWithEmpty = {
    ...overview,
    vaults: [...overview.vaults, { id: 'extra', notes: 0 }],
  };
  const vaults = new Map(snapshot.vaults);
  const view = () =>
    pathGraph(scene, { ...snapshot, overview: overviewWithEmpty, vaults }, NO_FILTERS, 'eng');
  // The overview counts derived notes alone. An unlisted vault can still have sources.
  expect(view()).toMatchObject({ incomplete: true, unlisted: 1 });
  const empty = { ...shared, folders: [], loaded: 0, total: 0, sources: [], edges: [] };
  vaults.set('extra', empty);
  expect(view()).toMatchObject({ incomplete: false, unlisted: 0 });
  vaults.set('extra', { ...empty, sources: shared.sources });
  expect(view().incomplete).toBe(true);
  vaults.set('extra', { ...empty, cut: true });
  expect(view().incomplete).toBe(true);
});

it('keeps sources from the starting vault when another shelf fills the budget', async () => {
  const { scene, snapshot } = await listed(
    [{ kind: 'citation', from: at('0', 'shared'), to: at('sources/0', 'shared') }],
    MAX_SOURCES,
  );
  const graph = pathGraph(scene, snapshot, NO_FILTERS, 'shared');
  expect(graph.limited).toBe(true);
  expect(findPath(graph, key('0', 'shared'), key('sources/0', 'shared')).steps).toHaveLength(1);
});

it('checks the starting vault before an earlier vault can exhaust the budget', async () => {
  const { scene, snapshot, eng } = await listed([
    { ...link('0', '1'), from: at('0', 'shared'), to: at('1', 'shared') },
  ]);
  const vaults = new Map(snapshot.vaults);
  vaults.set('eng', { ...eng, edges: Array<GraphEdge>(MAX_EDGES).fill(link('0', '0')) });
  const graph = pathGraph(scene, { ...snapshot, vaults }, NO_FILTERS, 'shared');
  expect(graph.limited).toBe(true);
  expect(findPath(graph, key('0', 'shared'), key('1', 'shared')).steps).toHaveLength(1);
});

it('omits bridges without a valid line on the chosen date', async () => {
  const { scene, snapshot } = await listed([link('0', '1'), link('1', '2')]);
  const asOf = '2026-12-01';
  const vaults = new Map(snapshot.vaults);
  for (const [id, vault] of vaults) vaults.set(id, { ...vault, asOf });
  for (const note of scene.notes.values()) note.note.valid_lines = note.key === key('1') ? 0 : 1;
  const graph = pathGraph(scene, { ...snapshot, vaults, asOf }, NO_FILTERS, 'eng');
  expect(graph.records.has(key('1'))).toBe(false);
  expect(findPath(graph, key('0'), key('2')).steps).toBeNull();
});

it('walks a shared citation backwards but never joins same-named sources across vaults', async () => {
  const cite = (from: string, vault: string): GraphEdge => ({
    kind: 'citation',
    from: at(from, vault),
    to: at('sources/0', vault),
  });
  const { graph } = await listed([cite('0', 'eng'), cite('1', 'eng'), cite('1', 'shared')]);
  expect(findPath(graph, key('0'), key('1')).steps).toEqual([
    { key: key('sources/0'), reverse: false, kind: 'citation', name: 'src' },
    { key: key('1'), reverse: true, kind: 'citation', name: 'src' },
  ]);
  expect(graph.incomplete).toBe(false);
  expect(findPath(graph, key('0'), key('1', 'shared'))).toEqual({ steps: null, truncated: false });
});

it('breaks ties consistently, terminates on cycles and ignores co-location on a repository', async () => {
  const anchor = (note: string): GraphEdge => ({
    kind: 'anchor',
    from: at(note),
    to: { repo: 'app' },
  });
  const edges = [
    link('0', '2'),
    link('2', '3'),
    link('0', '1'),
    link('1', '3'),
    link('3', '1'),
    anchor('3'),
    anchor('4'),
  ];
  for (const order of [edges, [...edges].reverse()]) {
    const { graph } = await listed(order);
    expect(findPath(graph, key('0'), key('3')).steps?.map((step) => step.key)).toEqual([
      key('1'),
      key('3'),
    ]);
    expect(findPath(graph, key('0'), key('4'))).toEqual({ steps: null, truncated: false });
  }
});

it('drops a bridge when hidden, stale or no longer in the readable overview', async () => {
  const bridge = at('0', 'shared');
  const { scene, snapshot, overview, eng, shared, graph } = await listed([
    { ...link('0', '0'), to: bridge },
    { ...link('1', '0'), to: bridge },
  ]);
  expect(findPath(graph, key('0'), key('1')).steps).toHaveLength(2);
  const hidden = pathGraph(
    scene,
    snapshot,
    { ...NO_FILTERS, hiddenVaults: new Set(['shared']) },
    'eng',
  );
  const reduced = pathGraph(
    scene,
    {
      ...snapshot,
      overview: {
        ...overview,
        vaults: [{ id: 'eng', notes: eng.loaded }],
      },
    },
    NO_FILTERS,
    'eng',
  );
  const vaults = new Map(snapshot.vaults);
  vaults.set('shared', { ...shared, asOf: '2025-01-01' });
  const stale = pathGraph(scene, { ...snapshot, vaults }, NO_FILTERS, 'eng');
  for (const view of [hidden, reduced, stale]) {
    expect(view.records.has(key('0', 'shared'))).toBe(false);
    expect(findPath(view, key('0'), key('1')).steps).toBeNull();
  }
  expect(stale.incomplete).toBe(true);
  expect(reduced.incomplete).toBe(true);
});

it('admits the last hop and reports a deeper frontier separately from a disconnected result', async () => {
  const { graph } = await listed(
    Array.from({ length: MAX_HOPS + 1 }, (_, i) => link(String(i), String(i + 1))),
  );
  expect(findPath(graph, key('0'), key(String(MAX_HOPS))).steps).toHaveLength(MAX_HOPS);
  expect(findPath(graph, key('0'), key(String(MAX_HOPS + 1)))).toEqual({
    steps: null,
    truncated: true,
  });
});

it('bounds graph work before traversal, even for discarded edges', async () => {
  const { scene, snapshot, eng } = await listed([], MAX_SOURCES + 1);
  const vaults = new Map(snapshot.vaults);
  let inspected = 0;
  const edges = Array<GraphEdge>(100_000).fill(link('0', '0'));
  edges[MAX_EDGES] = link('0', '1');
  vaults.set('eng', {
    ...eng,
    edges: new Proxy(edges, {
      get(target, prop, receiver) {
        if (typeof prop === 'string' && /^\d+$/.test(prop)) inspected++;
        return Reflect.get(target, prop, receiver) as unknown;
      },
    }),
  });
  const graph = pathGraph(scene, { ...snapshot, vaults }, NO_FILTERS, 'eng');
  expect(inspected).toBe(MAX_EDGES);
  expect(graph.limited).toBe(true);
  expect(graph.records.size).toBe(scene.notes.size + MAX_SOURCES);
  expect(findPath(graph, key('0'), key('1')).steps).toBeNull();
});

it('searches a large connected component without re-expanding its hub', async () => {
  const edges = Array.from({ length: MAX_SOURCES }, (_, i): GraphEdge => ({
    kind: 'citation',
    from: at('0'),
    to: at(`sources/${i}`),
  }));
  const { graph } = await listed(edges, MAX_SOURCES);
  const visits = vi.spyOn(graph.neighbours, 'get');
  expect(findPath(graph, key('0'), key('1'))).toEqual({ steps: null, truncated: false });
  expect(visits).toHaveBeenCalledTimes(MAX_SOURCES + 1);
});
