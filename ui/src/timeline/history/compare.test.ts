// What is said of a note or a link that is in one of two frames only, and the example.

import { describe, expect, it } from 'vitest';

import { noteKey } from '../../atlas/layout';
import { compareFrames } from './compare';
import { describeHistory } from './example';
import { HARBOR, HARBOR_VAULTS, REFUNDS, linksOf, on, readerFor, YEAR } from './testing';
import { SyntheticServer, type SyntheticVaults } from './synthetic';
import type { HistoryRequest } from './types';

const ENG: HistoryRequest = { scope: { vaults: ['eng'] }, ...YEAR, time: 'effective' };
const VAULTS: SyntheticVaults = {
  eng: [
    {
      path: 'plans/a.md',
      lines: [
        {
          id: 'a',
          date: '2026-02-01',
          effective: { from: '2026-02-01', to: '2026-06-01' },
          links: [{ repo: 'example.test/a' }],
        },
      ],
    },
    { path: 'plans/b.md', lines: [{ id: 'b', date: '2026-04-01' }] },
    { path: 'c.md', lines: [{ id: 'c', date: '2026-01-01' }] },
  ],
};

const load = async (vaults: SyntheticVaults, request: Partial<HistoryRequest> = {}) =>
  (await readerFor(new SyntheticServer(vaults), Object.keys(vaults)).load({ ...ENG, ...request }))
    .frames;
const ids = (items: ReadonlyArray<{ id: string }>) => items.map(({ id }) => id.split('\u0000')[1]);

describe('comparing two frames', () => {
  it('tells what came, what ended and what changed', async () => {
    const frames = await load(VAULTS);
    const { nodes, edges } = compareFrames(on(frames, '2026-02-01'), on(frames, '2026-12-31'));
    expect(ids(nodes.entered)).toEqual(['plans/b.md']);
    expect(ids(nodes.ended)).toEqual(['plans/a.md']);
    expect(nodes).toMatchObject({ removed: [], unknown: [], changed: [] });
    expect(linksOf(edges.ended)).toEqual(['a anchor a']);
    const harbor = await load(HARBOR_VAULTS, { scope: { vaults: [HARBOR] }, time: 'knowledge' });
    const late = compareFrames(on(harbor, '2026-02-03'), on(harbor, '2026-03-10'));
    expect(late.nodes.changed.map(({ after }) => after.path)).toEqual([REFUNDS]);
    expect(linksOf(late.edges.entered)).toEqual(['harbor-refunds citation harbor-call-2026-02-13']);
  });

  it('tells a note removed from the vault from one that ended', async () => {
    const before = on(await load(VAULTS), '2026-04-01');
    const [, , rest] = VAULTS['eng'] ?? [];
    const after = on(await load({ eng: rest ? [rest] : [] }), '2026-12-31');
    const { nodes, edges } = compareFrames(before, after);
    expect(ids(nodes.removed)).toEqual(['plans/a.md', 'plans/b.md']);
    expect(linksOf(edges.removed)).toEqual(['a anchor a']);
    expect(nodes).toMatchObject({ entered: [], ended: [], unknown: [] });
  });

  it('makes no claim about a note outside the other scope', async () => {
    const whole = on(await load(VAULTS), '2026-04-01');
    const plans = on(await load(VAULTS, { scope: { vaults: ['eng'], folder: 'plans' } }), YEAR.to);
    expect(compareFrames(whole, plans).nodes).toMatchObject({
      removed: [],
      unknown: [{ id: noteKey('eng', 'c.md'), side: 'after', why: 'scope' }],
    });
    const other = on(await load({ ops: [], ...VAULTS }, { scope: { vaults: ['ops'] } }), YEAR.to);
    expect(compareFrames(whole, other).nodes.unknown.map((u) => u.why)).toEqual([
      'scope',
      'scope',
      'scope',
    ]);
  });

  it('makes no claim about a link that is only undated in the other frame', async () => {
    const [refunds, shipping] = HARBOR_VAULTS[HARBOR] ?? [];
    if (!refunds || !shipping) throw new Error('the case has two notes');
    // The Relations section and, later, a line name the same link.
    const relations = [{ name: 'contradicts', note: REFUNDS }];
    const vaults = { [HARBOR]: [refunds, { ...shipping, relations }] };
    const frames = await load(vaults, { scope: { vaults: [HARBOR] }, time: 'knowledge' });
    const { edges } = compareFrames(on(frames, '2026-03-10'), on(frames, '2026-04-01'));
    expect(edges.unknown).toMatchObject([{ side: 'before', why: 'undated' }]);
    expect(linksOf(edges.entered)).toEqual(['harbor-shipping citation harbor-call-2026-02-13']);
  });

  it('keeps ids and links across vaults, and marks a far end outside the scope', async () => {
    const vaults: SyntheticVaults = {
      eng: [
        {
          path: 'a.md',
          lines: [{ id: 'a', written: '2026-02-01', date: '2026-02-01' }],
          relations: [{ name: 'depends_on', note: 'a.md', vault: 'ops' }],
        },
      ],
      ops: [{ path: 'a.md', lines: [{ id: 'a', written: '2026-03-01', date: '2026-03-01' }] }],
    };
    const both = await load(vaults, { scope: { vaults: ['eng', 'ops'] } });
    expect(on(both, '2026-02-01').undatedEdges).toEqual([]);
    const [link] = on(both, '2026-03-01').undatedEdges;
    expect(link?.outside).toBeUndefined();
    const alone = on(await load(vaults), '2026-12-31');
    expect(alone.undatedEdges).toMatchObject([{ id: link?.id, outside: true }]);
  });
});

describe('a link into a vault that no frame is about', () => {
  it('is not said to have ended when it is no longer listed', async () => {
    const links = [{ note: 'sources/s.md', vault: 'ops' }, { note: 'sources/own.md' }];
    const line = { id: 'a', written: '2026-02-01', date: '2026-02-01', links };
    const plain = { ...line, links: [] };
    const server = new SyntheticServer({ eng: [{ path: 'a.md', lines: [line] }], ops: [] });
    const reader = readerFor(server, ['eng', 'ops']);
    const { frames } = await reader.load(ENG);
    server.edit({ eng: [{ path: 'a.md', lines: [plain] }], ops: [] });
    const other = on((await reader.load(ENG)).frames, YEAR.to);
    const { edges } = compareFrames(on(frames, YEAR.to), other);
    expect(edges.unknown).toMatchObject([{ side: 'after', why: 'scope' }]);
    // The other link is of this vault, whose list of links is whole.
    expect(linksOf(edges.removed)).toEqual(['a citation own']);
    expect(edges.ended).toEqual([]);
  });
});

describe.each(['effective', 'knowledge'] as const)('a link that is gone, by %s', (time) => {
  const anchor = { repo: 'r' };
  const line = { id: 'a', written: '2026-02-01', date: '2026-02-01' };
  const linked = { eng: [{ path: 'a.md', lines: [{ ...line, links: [anchor] }] }] };
  const bare = { eng: [{ path: 'a.md', lines: [line] }] };
  const request = { ...ENG, time };
  const last = async (reader: ReturnType<typeof readerFor>, more: Partial<HistoryRequest> = {}) =>
    on((await reader.load({ ...request, ...more })).frames, YEAR.to);

  it('was removed when the vault has it no more', async () => {
    const server = new SyntheticServer(linked);
    const reader = readerFor(server, ['eng']);
    const before = await last(reader);
    server.edit(bare);
    const after = await last(reader);
    const { nodes, edges } = compareFrames(before, after);
    expect(nodes).toMatchObject({ ended: [], removed: [], unknown: [] });
    expect(linksOf(edges.removed)).toEqual(['a anchor r']);
    expect(edges).toMatchObject({ entered: [], ended: [], unknown: [] });
    // The other way round it is new.
    expect(linksOf(compareFrames(after, before).edges.entered)).toEqual(['a anchor r']);
  });

  it('was removed also when its note has nothing that counts on the other day', async () => {
    const server = new SyntheticServer(linked);
    const reader = readerFor(server, ['eng']);
    const before = await last(reader);
    server.edit(bare);
    const after = on((await reader.load(request)).frames, YEAR.from);
    const { nodes, edges } = compareFrames(before, after);
    expect(ids(nodes.ended)).toEqual(['a.md']);
    expect(linksOf(edges.removed)).toEqual(['a anchor r']);
  });

  it('is not known to be removed when the lists of links are cut, or pages are missing', async () => {
    const server = new SyntheticServer(linked);
    const before = await last(readerFor(server, ['eng']));
    server.edit(time === 'effective' ? bare : linked);
    const gapOf = async (more: Partial<HistoryRequest> = {}) =>
      compareFrames(before, await last(readerFor(server, ['eng']), more)).edges;
    server.rewrite = (graph) => ({ ...graph, edges: [], cut: true });
    const cut = await gapOf({ maxRequests: time === 'effective' ? 120 : 3 });
    const why = time === 'effective' ? 'cut' : 'budget';
    expect(cut).toMatchObject({ ended: [], removed: [], unknown: [{ side: 'after', why }] });
    // The note is on a page that was not read.
    server.rewrite = (graph) => graph;
    server.edit({ eng: [{ path: 'A.md', lines: [line] }, ...bare.eng] });
    server.pageNotes = 1;
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.cursor) throw new Error('lost');
    };
    expect(await gapOf()).toMatchObject({ ended: [], removed: [], unknown: [{ why: 'failed' }] });
  });

  it('is not known to be removed when the vault closed', async () => {
    const server = new SyntheticServer(linked);
    const before = await last(readerFor(server, ['eng']));
    server.closed.add('eng');
    const shut = await last(readerFor(server, ['eng']));
    expect(compareFrames(before, shut).edges).toMatchObject({
      removed: [],
      unknown: [{ why: 'access' }],
    });
  });
});

describe('a link that ended', () => {
  const links = [{ repo: 'r' }];
  const effective = { from: '2026-02-01', to: '2026-03-01' };
  const vaults = {
    eng: [
      {
        path: 'a.md',
        lines: [
          { id: 'a', date: '2026-02-01', effective, links },
          { id: 'b', date: '2026-02-01' },
        ],
      },
    ],
  };

  it('is still in the vault', async () => {
    const frames = await load(vaults);
    const { nodes, edges } = compareFrames(on(frames, '2026-02-01'), on(frames, '2026-03-01'));
    expect(nodes).toMatchObject({ ended: [], removed: [], unknown: [] });
    expect(linksOf(edges.ended)).toEqual(['a anchor r']);
    expect(edges).toMatchObject({ entered: [], removed: [], unknown: [] });
  });

  it('is not told from a deleted one without the list of links', async () => {
    const server = new SyntheticServer(vaults);
    server.rewrite = (graph, query) => (query.as_of ? graph : { ...graph, edges: [], cut: true });
    const { frames } = await readerFor(server, ['eng']).load(ENG);
    // On 1 March its note has another line; on 1 January it has none.
    for (const day of ['2026-03-01', YEAR.from]) {
      const { edges } = compareFrames(on(frames, '2026-02-01'), on(frames, day));
      expect(edges).toMatchObject({ ended: [], removed: [], unknown: [{ why: 'cut' }] });
    }
  });
});

describe('a link by stamp, when the listing lacks links', () => {
  it('was removed when the links of its note were read, and it is not one', async () => {
    const line = { id: 'a', written: '2026-02-01', date: '2026-02-01' };
    const [gone, kept] = [{ repo: 'gone' }, { repo: 'kept' }];
    const vaults = (...links: Array<{ repo: string }>) => ({
      eng: [{ path: 'a.md', lines: [{ ...line, links }] }],
    });
    const server = new SyntheticServer(vaults(gone, kept));
    server.rewrite = (graph) => ({ ...graph, edges: [], cut: true });
    const reader = readerFor(server, ['eng']);
    const request = { ...ENG, time: 'knowledge' } as const;
    const before = (await reader.load(request)).frames;
    server.edit(vaults(kept));
    const after = (await reader.load(request)).frames;
    const day = compareFrames(on(before, YEAR.to), on(after, YEAR.to)).edges;
    expect(linksOf(day.removed)).toEqual(['a anchor gone']);
    expect(day).toMatchObject({ ended: [], unknown: [] });
    // Before its note had a line, the other link had not come yet; it is not deleted.
    const early = compareFrames(on(before, YEAR.to), on(after, YEAR.from)).edges;
    expect(linksOf(early.removed)).toEqual(['a anchor gone']);
    expect(linksOf(early.ended)).toEqual(['a anchor kept']);
  });
});

describe('a link written while the history was read', () => {
  it('is not said to be removed, though the listing did not have it', async () => {
    const line = { id: 'a', date: '2026-02-01' };
    const server = new SyntheticServer({ eng: [{ path: 'a.md', lines: [line] }] });
    server.onCall = () => {
      if (server.calls.length < 2) return;
      server.onCall = () => undefined;
      server.edit({ eng: [{ path: 'a.md', lines: [{ ...line, links: [{ repo: 'r' }] }] }] });
    };
    const { frames } = await readerFor(server, ['eng']).load(ENG);
    const [first, last] = [on(frames, YEAR.from), on(frames, YEAR.to)];
    expect(linksOf(last.edges)).toEqual(['a anchor r']);
    const { edges } = compareFrames(last, first);
    expect(edges).toMatchObject({ ended: [], removed: [], unknown: [{ why: 'changed' }] });
  });
});

describe('a link to a note outside the scope of one frame', () => {
  it('goes by what the other frame says of that note', async () => {
    const line = { id: 'a', date: '2026-02-01', links: [{ note: 'reviews/z.md' }] };
    const server = new SyntheticServer({
      eng: [
        { path: 'plans/a.md', lines: [line] },
        { path: 'reviews/z.md', lines: [{ id: 'z', date: '2026-02-01' }] },
      ],
    });
    server.pageNotes = 1;
    const reader = readerFor(server, ['eng']);
    const plans = await reader.load({ ...ENG, scope: { vaults: ['eng'], folder: 'plans' } });
    const before = on(plans.frames, YEAR.to);
    expect(before.edges).toMatchObject([{ outside: true }]);
    // The second page, with the note at the far end, does not fit in this one.
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.cursor) throw new Error('lost');
    };
    const after = on((await reader.load(ENG)).frames, YEAR.to);
    expect(ids(after.nodes)).toEqual(['plans/a.md']);
    const { edges } = compareFrames(before, after);
    expect(edges).toMatchObject({ ended: [], removed: [], unknown: [{ side: 'after' }] });
  });
});

describe('the example', () => {
  it('says each frame in a line, and what it does not know', async () => {
    const request: HistoryRequest = { scope: { vaults: [HARBOR] }, ...YEAR, time: 'knowledge' };
    const server = new SyntheticServer(HARBOR_VAULTS);
    const history = await readerFor(server, [HARBOR], '2026-04-30').load(request);
    expect(describeHistory(history)).toEqual([
      '2026-01-01: 0 notes, 0 links',
      '2026-02-02: 1 note, 1 link; + Harbor refunds',
      '2026-02-03: 2 notes, 2 links; + Harbor shipping',
      '2026-03-10: 2 notes, 3 links; ~ Harbor refunds',
      '2026-04-01: 2 notes, 5 links; ~ Harbor shipping',
      '2026-04-30: 2 notes, 5 links',
      '2026-12-31: not known (team/harbor: future)',
    ]);
  });
});
