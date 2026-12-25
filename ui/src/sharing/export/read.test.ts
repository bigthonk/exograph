import { expect, it } from 'vitest';

import type { Graph } from '../../api/generated';
import { HIDDEN, SCOPES, TODAY, VAULT, World } from '../../recap/review/testing';
import { shareReader } from './read';

const ENDS = { before: '2026-12-20', after: TODAY };
const signal = () => new AbortController().signal;

it('lists every page of the recap’s projects on both days, and only reads', async () => {
  const world = new World();
  const reading = await shareReader(world.api, SCOPES)(ENDS, signal());
  expect(reading.before.complete && reading.after.complete).toBe(true);
  expect(reading.after.notes).toHaveLength(96);
  expect(reading.before.notes.filter((n) => n.valid_lines > 0)).toHaveLength(41);
  expect(world.calls.filter((call) => call === `graph ${VAULT} ${TODAY}`)).toHaveLength(3);
  expect(world.calls.at(0)).toBe('session');
  expect(world.calls.at(-1)).toBe('session');
});

it('does not ask for a project out of reach', async () => {
  const world = new World();
  const scopes = [...SCOPES, { vault: HIDDEN, folder: null }];
  const reading = await shareReader(world.api, scopes)(ENDS, signal());
  expect(world.calls.join()).not.toContain(HIDDEN);
  expect(reading.after.complete).toBe(true);
});

it('counts a note once when a project lies in another', async () => {
  const scopes = [
    { vault: VAULT, folder: null },
    { vault: VAULT, folder: 'canary-old' },
  ];
  const reading = await shareReader(new World().api, scopes)(ENDS, signal());
  expect(reading.after.notes).toHaveLength(70);
  expect(reading.after.complete).toBe(true);
});

const vaultOf = (graph: Graph) => {
  const [vault] = graph.vaults;
  if (!vault) throw new Error('no vault');
  return vault;
};
it.each<[string, (graph: Graph) => Graph]>([
  ['a shortened answer', (g) => ({ ...g, cut: true })],
  ['a shortened vault', (g) => ({ ...g, vaults: [{ ...vaultOf(g), cut: true }] })],
  ['another vault', (g) => ({ ...g, vaults: [{ ...vaultOf(g), id: 'org-other' }] })],
  ['another day', (g) => ({ ...g, resolved: { input: TODAY, date: '2020-01-01' } })],
  [
    'no day',
    (g) => {
      const { resolved: day, ...rest } = g;
      return day ? rest : g;
    },
  ],
  ['a page that comes again', (g) => (g.more ? { ...g, cursor: '25' } : g)],
  [
    'more without a way to it',
    (g) => {
      const { cursor: next, ...rest } = g;
      return next ? rest : g;
    },
  ],
  ['fewer notes than it counts', (g) => ({ ...g, vaults: [{ ...vaultOf(g), notes: 99 }] })],
])('calls a listing with %s incomplete', async (_name, change) => {
  const world = new World();
  world.change = change;
  const reading = await shareReader(world.api, SCOPES)(ENDS, signal());
  expect(reading.after.complete).toBe(false);
});

it('stops at its limit of pages, and calls that incomplete', async () => {
  const reading = await shareReader(new World().api, SCOPES, 2)(ENDS, signal());
  expect(reading.after.complete).toBe(false);
});

it('gives nothing when access ends between two pages, or another viewer answers', async () => {
  const world = new World();
  world.change = (graph) => {
    world.revoke(VAULT);
    return graph;
  };
  await expect(shareReader(world.api, SCOPES)(ENDS, signal())).rejects.toThrow();

  const other = new World();
  other.change = (graph) => {
    const { caller } = other.session;
    other.session = { ...other.session, caller: { ...caller, actor: 'person:bob' } };
    return graph;
  };
  const reading = await shareReader(other.api, SCOPES)(ENDS, signal());
  expect(reading.before.complete || reading.after.complete).toBe(false);
});

it('stops asking when it is cancelled', async () => {
  const world = new World();
  const stop = new AbortController();
  world.change = (graph) => {
    stop.abort();
    return graph;
  };
  await expect(shareReader(world.api, SCOPES)(ENDS, stop.signal)).rejects.toThrow();
  expect(world.calls).toHaveLength(3);
});
