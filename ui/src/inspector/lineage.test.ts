import { expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { ReadResult } from '../api/generated';
import { noteLoc, obsLine, scriptedClient, VAULT } from '../provenance/testing';
import { choices, compare, identity, type Observation } from './lineage';

function row(note: string, ...parents: string[]): Observation {
  return {
    line: obsLine({
      loc: noteLoc(1, 'aaaaaaaaaaaa', VAULT, note),
      category: parents.length ? 'supersedes' : 'fact',
      pointers: parents.map((target) => ({
        type: 'supersedes',
        target,
        line_id: 'aaaaaaaaaaaa',
        resolved: true,
      })),
    }),
    raw: '- [fact] Same words',
  };
}

function read({ line, raw }: Observation): ReadResult {
  return { loc: line.loc, text: raw ?? '', lines: [line], truncated: false };
}

function server(...records: Observation[]) {
  return scriptedClient((tool, args) => {
    const match = records.find(({ line }) => line.loc.note === args['note']);
    if (!match || tool !== 'read' || args['vault'] !== VAULT) {
      return new ApiError(404, 'not_found', 'Restricted parent');
    }
    return read(match);
  });
}

const signal = new AbortController().signal;

it('follows a fork across notes through a further correction and discards an older shared root', async () => {
  const before = row('before');
  const fork = row('fork', 'before');
  const first = row('first', 'fork');
  const next = row('next', 'first');
  const other = row('other', 'fork', 'before');
  fork.line.superseded_by = [first.line.loc, other.line.loc];
  first.line.superseded_by = [next.line.loc];
  const api = server(before, fork, first, next, other);
  const { found } = await choices(api, fork, [fork], undefined, signal);
  expect([...found.keys()]).toEqual([fork, first, other, next].map(identity));
  expect(await compare(api, next, other, signal)).toEqual({
    shared: [fork],
    left: [first],
    right: [],
    roots: 1,
    sameChain: false,
  });
  expect(await compare(api, next, first, signal)).toMatchObject({ sameChain: true });
});

it('never joins identical text and ids in different notes, or follows endorsements', async () => {
  const left = row('left', 'one');
  left.line.pointers.push({
    type: 'endorses',
    target: 'two',
    line_id: 'aaaaaaaaaaaa',
    resolved: true,
  });
  const right = row('right', 'two');
  const api = server(row('one'), row('two'));
  expect(await compare(api, left, right, signal)).toMatchObject({
    shared: [],
    roots: 2,
    sameChain: false,
  });
  expect(api.calls).toHaveLength(2);
});

it('retains both incomparable shared observations despite a shorter path to one of them', async () => {
  const a = row('a');
  const b = row('b');
  const result = await compare(
    server(a, b, row('via', 'b')),
    row('left', 'a', 'via'),
    row('right', 'a', 'b'),
    signal,
  );
  expect(result).toMatchObject({ shared: [a, b], roots: 2 });
});

it('withholds the comparison on a cycle, even after a shared observation', async () => {
  const first = row('a', 'b');
  const api = server(first, row('b', 'a'));
  expect(await compare(api, first, row('c', 'a'), signal)).toEqual({ stopped: 'cycle' });
  expect(api.calls).toHaveLength(2);
});

it('does not read unresolved pointers or disclose failed choices, and keeps readable siblings', async () => {
  const selected = row('root');
  const visible = row('visible', 'root');
  selected.line.superseded_by = [row('hidden').line.loc, visible.line.loc];
  const api = server(visible, selected);
  const choicesRead = await choices(api, selected, [selected], undefined, signal);
  expect(choicesRead.stopped).toBe('incomplete');
  expect([...choicesRead.found.keys()]).toEqual([identity(visible)]);
  expect(api.calls.map((call) => call.args['note'])).toEqual(['hidden', 'visible', 'root']);
  const missing = row('other', 'hidden');
  for (const pointer of missing.line.pointers) pointer.resolved = false;
  expect(await compare(api, missing, visible, signal)).toEqual({ stopped: 'incomplete' });
  expect(api.calls).toHaveLength(3);
});

it('does not infer a negative answer from a denied, stale, partial or wrong-vault read', async () => {
  const left = row('left', 'root');
  const right = row('right', 'root');
  const parent = read(row('root'));
  for (const reply of [
    new ApiError(404, 'not_found', 'Restricted parent'),
    { ...parent, cut: true },
    { ...parent, loc: { ...parent.loc, vault: 'elsewhere' } },
    { ...parent, loc: { ...parent.loc, checksum: 'different' } },
    { ...parent, lines: [], truncated: true, next: [1, 1] },
  ]) {
    const api = scriptedClient(() => reply);
    expect(await compare(api, left, right, signal)).toEqual({ stopped: 'incomplete' });
    expect(api.calls).toHaveLength(1);
  }
});

it('bounds duplicate pointers independently of reads and caps ever-advancing pages', async () => {
  const left = row('left', ...Array<string>(100).fill('one'));
  const right = row('right', 'one');
  const api = server(row('one'));
  expect(await compare(api, left, right, signal)).toEqual({ stopped: 'limit' });
  expect(api.calls).toHaveLength(1);
  let n = 0;
  const endless = scriptedClient(() => {
    n++;
    return { loc: noteLoc(n, 'bbbbbbbbbbbb'), text: '', truncated: true, next: [n + 1, n + 1] };
  });
  expect(await compare(endless, left, right, signal)).toEqual({ stopped: 'limit' });
  expect(endless.calls).toHaveLength(32);
});

it('cancels choice discovery without reporting a traversal limit', async () => {
  const controller = new AbortController();
  const first = row('root');
  first.line.superseded_by = [row('left').line.loc];
  const api = server();
  controller.abort();
  const result = await choices(api, first, [first], undefined, controller.signal);
  expect(result.stopped).toBe('incomplete');
  expect(api.calls).toHaveLength(0);
});

it('discovers a sibling across notes through an ended fork and an ended intermediate', async () => {
  const fork = row('Alder');
  const earlier = row('Earlier', 'Alder');
  const first = row('Birch', 'Earlier');
  const second = row('Cedar', 'Alder');
  const later = row('Later', 'Birch');
  fork.line.valid = { from: '2026-01-12', to: '2026-04-06' };
  earlier.line.valid = { from: '2026-04-06', to: '2026-04-07' };
  first.line.valid = { from: '2026-04-07', to: '2026-06-01' };
  second.line.valid = { from: '2026-04-06' };
  later.line.valid = { from: '2026-06-01' };
  fork.line.superseded_by = [earlier.line.loc, second.line.loc];
  earlier.line.superseded_by = [first.line.loc];
  first.line.superseded_by = [later.line.loc];
  const api = server(fork, earlier, first, second, later);
  const result = await choices(api, first, [first], '2026-04-20', signal);
  expect(result.stopped).toBeUndefined();
  expect([...result.found.keys()]).toEqual([identity(first), identity(second)]);
  expect(await compare(api, first, second, signal)).toMatchObject({
    shared: [fork],
    left: [earlier],
    right: [],
  });
});
