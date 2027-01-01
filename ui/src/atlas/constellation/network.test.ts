import { expect, it } from 'vitest';
import { makeFixtureWorld, answerFromWorld } from '../fixture';
import { buildScene, buildWorld, NO_FILTERS } from '../model';
import { network, traversal } from './network';

const world = makeFixtureWorld(['shared', 'eng'], 130);
const overview = answerFromWorld(world, {});
const scene = buildScene(
  buildWorld(overview.vaults, world.reefs),
  world.vaults.map(({ id }) => {
    const result = answerFromWorld(world, { vault: id });
    const v = result.vaults[0];
    return { id, folders: v?.folders ?? [], sources: v?.sources ?? [], edges: result.edges };
  }),
);

it('drops hidden endpoints and only traverses real connections', () => {
  const g = network(scene, { ...NO_FILTERS, hiddenVaults: new Set(['shared']) }, null, null, []);
  expect(g.notes.length).toBeGreaterThan(0);
  expect(g.points.every((p) => p.vault !== 'shared')).toBe(true);
  expect(g.edges.length).toBeGreaterThan(0);
  for (const { a, b } of g.edges) {
    expect(a.links.has(b) && b.links.has(a)).toBe(true);
    expect(g.stars.get(a.key)).toBe(a);
    expect(g.stars.get(b.key)).toBe(b);
  }
  const first = g.notes[0];
  if (!first) throw new Error('Empty graph');
  const order = traversal(g, first);
  expect(order[0]).toBe(first);
  expect(order.slice(1, 1 + first.links.size)).toEqual([...first.links.keys()]);
  expect(new Set(order).size).toBe(g.points.length);
  expect(order.length).toBe(g.points.length);
});
it('keeps the layout stable and drops inactive notes and their links for an as-of view', () => {
  const later = network(scene, NO_FILTERS, null, null, []);
  const again = network(scene, NO_FILTERS, null, null, []);
  expect(again.points.map((s) => [s.key, s.x, s.y])).toEqual(
    later.points.map((s) => [s.key, s.x, s.y]),
  );
  const [first, ...others] = scene.notes.values();
  if (!first) throw new Error('Empty graph');
  const inactive = { ...first, note: { ...first.note, valid_lines: 0 } };
  const past = network(
    { ...scene, notes: new Map([inactive, ...others].map((p) => [p.key, p])) },
    NO_FILTERS,
    null,
    '2025-01-01',
    [],
  );
  expect(past.stars.has(first.key)).toBe(false);
  expect(past.edges.some(({ a, b }) => a.key === first.key || b.key === first.key)).toBe(false);
});
