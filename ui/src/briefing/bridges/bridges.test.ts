import { expect, it } from 'vitest';

import type { GraphEdge, Link } from '../../api/generated';
import { LIMITS, rankBridges, type BridgeNote } from './index';

function note(path: string, fields: Partial<BridgeNote> = {}): BridgeNote {
  return {
    loc: { vault: 'org', note: path, checksum: 'revision-' + path, lines: [5, 5] },
    title: path,
    written: '2025-12-01',
    provenance: 'stated',
    ...fields,
  };
}

function link(
  from: BridgeNote,
  to: BridgeNote,
  kind: 'relation' | 'citation' = 'relation',
): GraphEdge {
  return {
    from: { vault: from.loc.vault, note: from.loc.note },
    to: { vault: to.loc.vault, note: to.loc.note },
    kind,
    ...(kind === 'relation' && { name: 'mentions' }),
  };
}

const current = note('tickets.md', {
  written: '2026-12-01',
  concepts: ['capacity', 'seat allocation'],
});
const seats = note('seats.md');
const hall = note('sources/capacity.md', { provenance: null });
const chain = [link(current, seats), link(seats, hall, 'citation')];

function rank(others: BridgeNote[], edges: GraphEdge[] = []) {
  return rankBridges({ focus: current.loc, visible: [current, ...others], edges }).bridges;
}

it('eval/impact: finds Capacity from Tickets through Seating, beyond the direct citations', () => {
  const plan = note('sources/plan.md');
  const lunch = note('lunch.md');
  const order = note('order.md');
  const badges = note('badges.md');
  const garage = note('sources/capacity.md', {
    loc: { ...hall.loc, vault: 'person/alex', checksum: 'garage' },
  });
  const parking = note('parking.md', {
    loc: { vault: 'person/alex', note: 'parking.md', checksum: 'parking' },
  });
  const edges = [
    ...chain,
    link(seats, current),
    link(current, plan, 'citation'),
    link(lunch, plan, 'citation'),
    link(order, plan, 'citation'),
    link(badges, plan, 'citation'),
    link(badges, lunch),
    link(parking, garage, 'citation'),
  ];
  const others = [seats, plan, lunch, order, badges, garage, parking];
  // The original source has no stamp, so it cannot be an older endpoint.
  const unstamped = { loc: hall.loc, title: hall.title, provenance: null };
  expect(rank([...others, unstamped], edges)).toEqual([]);
  const result = rank([...others, hall], edges);
  expect(result.map((b) => b.older.loc)).toEqual([hall.loc]);
  const bridge = result[0];
  expect(bridge).toMatchObject({
    current: { loc: current.loc, written: current.written, provenance: current.provenance },
    older: hall,
    established: { kind: 'chain', via: seats.loc, edges: chain },
    score: { path: 4, evidence: 0, concepts: 0, total: 4 },
  });
  expect(bridge?.inference.whyNow).toContain('2026-12-01');
  expect(bridge?.inference.whyNow).toContain(seats.loc.note);
  expect(bridge?.inference.uncertainty).toContain('note');
});

const labels = ['  capacity ', 'SEAT allocation', 'Capacity'];
const match = note('archive.md', { concepts: labels, provenance: 'hunch' });
const source = note('survey.md');
const citations = [link(current, source, 'citation'), link(match, source, 'citation')];

it('ranks a specific shared citation above a chain and a label-only inference', () => {
  const third = note('prior.md', { concepts: ['fare bands', 'paper pass'] });
  const focus = { ...current, concepts: [...labels, 'fare bands', 'paper pass'] };
  const visible = [focus, match, seats, hall, source, third];
  const edges = [...chain, ...citations, ...citations];
  const result = rankBridges({ focus: focus.loc, visible, edges });
  expect(result.bridges.map((b) => b.older.loc)).toEqual([match.loc, hall.loc, third.loc]);
  expect(result.bridges[0]).toMatchObject({
    established: { kind: 'shared-citation', via: source.loc, edges: citations, degree: 2 },
    inference: { concepts: ['capacity', 'seat allocation'] },
    score: { evidence: 6, path: 0, concepts: 2, total: 8 },
  });
  expect(result.bridges[0]?.inference.whyNow).toContain('survey.md');
  expect(result.bridges[0]?.inference.whyNow).toContain('seat allocation');
  expect(result.bridges[2]?.established).toBeNull();
  expect(result.bridges[2]?.inference.uncertainty).toContain('labels');
  expect(
    rankBridges({ focus: focus.loc, visible: visible.reverse(), edges: edges.reverse() }),
  ).toEqual(result);
});

it('ignores title collisions, a single ambiguous label and common subjects', () => {
  expect(
    rank([note('disk.md', { title: current.title, concepts: ['capacity', 'capacity'] })]),
  ).toEqual([]);
  expect(rank([match, note('other.md', { concepts: labels })])).toEqual([]);
  expect(rank([seats, hall])).toEqual([]);
});

it('never uses a hidden intermediate, even with an identically named note in another vault', () => {
  const twin = { ...seats, loc: { ...seats.loc, vault: 'team/desk' } };
  expect(rank([twin, hall], chain)).toEqual([]);
  expect(rank([seats], chain)).toEqual([]);
  expect(rank([hall, { ...seats, template: true }], chain)).toEqual([]);
  expect(
    rank(
      [hall, seats],
      chain.map((edge) => ({ ...edge, cut: true })),
    ),
  ).toEqual([]);
  // Hidden neighbours cannot change scores or the degree of a visible path.
  expect(rank([seats, hall], [...chain, link(seats, twin)])).toEqual(rank([seats, hall], chain));
  expect(rankBridges({ focus: twin.loc, visible: [seats, hall], edges: chain })).toEqual({
    status: 'no-focus',
    bridges: [],
  });
});

it('discounts popular intermediates and rejects a hub as the only connection', () => {
  const others = [note('a'), note('b'), note('c')];
  const extra = others.map((n) => link(n, seats));
  expect(rank([seats, hall, ...others], [...chain, ...extra.slice(0, 1)])[0]?.score.path).toBe(3);
  expect(rank([seats, hall, ...others], [...chain, ...extra])).toEqual([]);
});

it('uses the strongest path only and subtracts the endpoint hub penalty', () => {
  const links = [link(current, seats), link(seats, match), ...citations];
  const neighbours = [note('catalog'), note('index'), note('links')];
  const result = rank(
    [source, seats, match, ...neighbours],
    [...links, ...neighbours.map((n) => link(n, match))],
  );
  expect(result[0]?.established?.kind).toBe('shared-citation');
  expect(result[0]?.score).toEqual({ evidence: 6, path: 0, concepts: 2, hubPenalty: 2, total: 6 });
});

it('retains reverse chains in recorded order and skips direct links either way', () => {
  const reverse = [link(hall, seats), link(seats, current)];
  expect(rank([seats, hall], reverse)[0]?.established?.edges).toEqual(reverse);
  for (const direct of [link(current, match), link(match, current)]) {
    expect(rank([match, source], [...citations, direct])).toEqual([]);
  }
});

it('keeps one result per import, skips copies of the focus, templates and copies of direct neighbours', () => {
  const copy = note('copy.md', { concepts: labels, origin: match.loc.checksum });
  expect(rank([copy, match, source], citations).map((b) => b.older.loc)).toEqual([match.loc]);
  expect(rank([match, copy], [link(current, copy)])).toEqual([]);
  expect(rank([{ ...match, template: true }])).toEqual([]);
  expect(rank([{ ...match, origin: current.loc.checksum }])).toEqual([]);
});

it('counts originals for evidence, endpoint degree and direct neighbours without joining paths through copies', () => {
  const original = { ...match, origin: 'mail-1' };
  const copies = ['copy-1', 'copy-2', 'copy-3'].map((path) => ({
    ...match,
    loc: { ...match.loc, note: path },
  }));
  const result = rank(
    [original, source, ...copies],
    [...citations, ...copies.map((copy) => link(copy, source, 'citation'))],
  );
  expect(result).toHaveLength(1);
  expect(result[0]?.score.evidence).toBe(6);
  expect(result[0]?.established?.degree).toBe(2);
  expect(rank([original, ...copies], [link(current, copies[0] ?? original)])).toEqual([]);
  const twin = note('tickets-copy.md', { origin: current.loc.checksum });
  expect(rank([twin, match], [link(twin, match)])).toEqual([]);
  const neighbours = Array.from({ length: 4 }, (_, i) => note(`n${i}`, { origin: 'topic' }));
  expect(
    rank(
      [match, ...neighbours],
      neighbours.map((n) => link(n, match)),
    )[0]?.score.hubPenalty,
  ).toBe(0);
  const clone = note('seats-copy.md', { origin: seats.loc.checksum });
  expect(rank([seats, clone, hall], [link(current, seats), link(clone, hall)])).toEqual([]);
});

it('does not treat shortened links or repository anchors as path evidence', () => {
  expect(rank([match], [{ ...link(current, match), cut: true }])).toEqual([]);
  expect(rank([{ ...match, cut: true }])).toEqual([]);
  expect(
    rank([seats, hall], [{ ...link(current, seats), kind: 'anchor' }, link(seats, hall)]),
  ).toEqual([]);
});

it('ignores long labels, labels shared by nine originals and label-only hubs', () => {
  const concepts = ['capacity', 'x'.repeat(81)];
  expect(
    rankBridges({
      focus: current.loc,
      visible: [
        { ...current, concepts },
        { ...match, concepts },
      ],
      edges: [],
    }).bridges,
  ).toEqual([]);
  const many = Array.from({ length: 50 }, (_, i) =>
    note(`n${i}`, { concepts: i < 7 ? labels : [] }),
  );
  expect(rank([match, ...many])).toEqual([]);
  const peers = many.slice(-4);
  expect(
    rank(
      [match, ...peers],
      peers.map((n) => link(match, n)),
    ),
  ).toEqual([]);
});

it('suppresses direct replacements and endorsements omitted by the graph', () => {
  const input = { focus: current.loc, visible: [current, match, source], edges: citations };
  const replaces: Link = {
    kind: 'relation',
    name: 'supersedes',
    from: current.loc,
    to: match.loc,
    depth: 1,
  };
  const endorses: Link = { ...replaces, name: 'endorses', from: match.loc, to: current.loc };
  for (const pointer of [replaces, endorses]) {
    expect(rankBridges({ ...input, links: [pointer] }).bridges).toEqual([]);
  }
  const ignored: Link[] = [
    { ...replaces, to: seats.loc },
    { ...replaces, kind: 'evidence' },
    { ...replaces, from: { ...current.loc, cut: true } },
    { ...replaces, to: { ...match.loc, cut: true } },
  ];
  expect(rankBridges({ ...input, links: ignored })).toEqual(rankBridges(input));
  expect(rankBridges({ ...input, links: Array<Link>(LIMITS.edges).fill(replaces) }).status).toBe(
    'over-budget',
  );
});

it('prefers the oldest recording when imports have equal support', () => {
  const copy = note('a/copy.md', {
    origin: match.loc.checksum,
    written: '2026-11-30',
    concepts: labels,
  });
  expect(rank([match, copy]).map((b) => b.older.loc)).toEqual([match.loc]);
});

it('prefers a citation over parallel relations and sorts those by name', () => {
  const mentions = link(current, source);
  const edges = [mentions, ...citations];
  for (const order of [edges, [...edges].reverse()]) {
    expect(rank([source, match], order)[0]?.established?.edges).toEqual(citations);
  }
  const earlier = { ...link(current, seats), name: 'depends' };
  const parallel = [...chain, earlier];
  for (const order of [parallel, [...parallel].reverse()]) {
    expect(rank([seats, hall], order)[0]?.established?.edges[0]).toEqual(earlier);
  }
});

it('requires a previous recording in another project or at least 90 days earlier', () => {
  const recent = { ...match, written: '2026-11-30' };
  expect(rank([recent])).toEqual([]);
  expect(rank([{ ...match, written: '2026-09-03' }])).toEqual([]);
  expect(rank([{ ...match, written: '2026-09-02' }])).toHaveLength(1);
  expect(rank([{ ...recent, loc: { ...recent.loc, note: 'ops/a.md' } }])).toHaveLength(1);
  for (const written of ['2025-02-29', '2025-12', '2026-12-01', '2026-12-02']) {
    expect(rank([{ ...match, written }])).toEqual([]);
  }
});

it('breaks ties by vault and path, caps results and declines oversized inputs', () => {
  const others = ['d', 'b', 'a', 'c'].map((path) => note(path));
  const visible = [...others];
  const edges = others.flatMap((n) => {
    const via = note(n.title + '-middle');
    visible.push(via);
    return [link(current, via), link(via, n)];
  });
  expect(rank(visible, edges).map((b) => b.older.title)).toEqual(['a', 'b', 'c']);
  for (const input of [
    { visible: Array<BridgeNote>(LIMITS.notes + 1).fill(current), edges: [] },
    { visible: [current], edges: Array<GraphEdge>(LIMITS.edges + 1).fill(link(current, match)) },
    {
      visible: [{ ...current, concepts: Array<string>(LIMITS.concepts + 1).fill('pass') }],
      edges: [],
    },
  ]) {
    expect(rankBridges({ focus: current.loc, ...input })).toEqual({
      status: 'over-budget',
      bridges: [],
    });
  }
});

it('measures top-three quality and latency on a thousand visible notes', () => {
  const hub = note('index.md');
  const hidden = note('hidden.md');
  const third = note('prior.md', { concepts: ['fare bands', 'paper pass'] });
  const focus = {
    ...current,
    concepts: [...labels, 'fare bands', 'paper pass', 'status', 'weekly'],
  };
  const visible = [focus, match, source, seats, hall, third, hub];
  const edges = [...chain, ...citations, link(current, hub, 'citation'), link(current, hidden)];
  for (let i = visible.length; i < 1000; i++) {
    const noise = note(`disk/${i}.md`, {
      title: current.title,
      concepts: ['status', 'weekly', 'capacity'],
    });
    visible.push(noise);
    edges.push(link(noise, hub, 'citation'), link(hidden, noise));
  }
  const run = () =>
    rankBridges({ focus: focus.loc, visible, edges }).bridges.map((b) => b.older.loc.note);
  const expected = [match.loc.note, hall.loc.note, third.loc.note];
  expect(run()).toEqual(expected);
  const samples = Array.from({ length: 25 }, () => {
    const start = performance.now();
    const result = run();
    const elapsed = performance.now() - start;
    expect(result).toEqual(expected);
    return elapsed;
  }).sort((a, b) => a - b);
  console.info(
    'Bridges: 3/3 expected in order, 1000 notes,',
    edges.length,
    'edges. Median and p95 (ms):',
    samples[12],
    samples[23],
  );
});

it('measures one dense snapshot at the note, label and edge limits', () => {
  const concepts = Array.from({ length: LIMITS.concepts }, (_, i) => `subject ${i}`);
  const visible = Array.from({ length: LIMITS.notes }, (_, i) => note(`n${i}`, { concepts }));
  const edges = Array.from({ length: LIMITS.edges }, (_, i) => {
    const from = visible[i % visible.length];
    const to = visible[(i + 1 + Math.floor(i / visible.length)) % visible.length];
    if (!from || !to) throw new Error('Missing fixture node');
    return link(from, to);
  });
  const focus = { ...current, loc: note('n0').loc };
  visible[0] = { ...focus, concepts };
  const start = performance.now();
  const result = rankBridges({ focus: focus.loc, visible, edges });
  console.info('Dense snapshot, ms', performance.now() - start);
  expect(result).toEqual({ status: 'ranked', bridges: [] });
});
