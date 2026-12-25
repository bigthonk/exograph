// What a frame shows of its day, and that nothing of a later day gets into it.

import { describe, expect, it } from 'vitest';

import { noteKey } from '../../atlas/layout';
import {
  HARBOR,
  HARBOR_VAULTS,
  REFUNDS,
  SHIPPING,
  daysFrom,
  linksOf,
  notesOf,
  on,
  readerFor,
  YEAR,
} from './testing';
import { SyntheticServer, type SyntheticNote } from './synthetic';
import type { HistoryRequest } from './types';

const HARBOR_YEAR: Omit<HistoryRequest, 'time'> = { scope: { vaults: [HARBOR] }, ...YEAR };

const harbor = (time: HistoryRequest['time'], today?: string) =>
  readerFor(new SyntheticServer(HARBOR_VAULTS), [HARBOR], today).load({ ...HARBOR_YEAR, time });

describe('a late correction', () => {
  it('counts by its dates of effect from the day it applies', async () => {
    const { frames } = await harbor('effective');
    expect(frames.map((f) => f.day)).toEqual([
      '2026-01-01',
      '2026-02-02',
      '2026-02-16',
      '2026-04-01',
      '2026-12-31',
    ]);
    expect(notesOf(on(frames, '2026-01-01'))).toEqual([]);
    expect(notesOf(on(frames, '2026-02-02'))).toEqual([`${REFUNDS} 1/1`, `${SHIPPING} 1/1`]);
    // The 80 euros apply: one line, and the source is the call it cites.
    const changed = on(frames, '2026-02-16');
    expect(notesOf(changed)).toEqual([`${REFUNDS} 1/1`, `${SHIPPING} 1/1`]);
    expect(changed.nodes[0]?.categories).toEqual(['supersedes']);
    expect(linksOf(changed.edges)).toContain('harbor-refunds citation harbor-call-2026-02-13');
  });

  it('counts by its stamp from the day it was written, and ends the line it replaces then', async () => {
    const { frames } = await harbor('knowledge');
    expect(frames.map((f) => f.day)).toEqual([
      '2026-01-01',
      '2026-02-02',
      '2026-02-03',
      '2026-03-10',
      '2026-04-01',
      '2026-12-31',
    ]);
    // The 50 euros were all there was, and nothing had ended them: today's `valid.to` of 16
    // February comes from a line of 10 March.
    const before = on(frames, '2026-02-03');
    expect(before.nodes[0]).toMatchObject({
      path: REFUNDS,
      lines: 1,
      applies: 1,
      unclear: 0,
      categories: ['decision'],
      applyingIds: ['limit-50'],
      stamps: ['2026-02-02'],
    });
    const after = on(frames, '2026-03-10');
    expect(after.nodes[0]).toMatchObject({
      lines: 2,
      applies: 1,
      applyingIds: ['limit-80'],
      stamps: ['2026-02-02', '2026-03-10'],
    });
    expect(after.sourceDates).toEqual(['2026-02-02', '2026-02-03', '2026-03-10']);
  });

  it('still applies between the change and the correction', async () => {
    const reader = readerFor(new SyntheticServer(HARBOR_VAULTS), [HARBOR]);
    const { frames } = await reader.load({
      ...HARBOR_YEAR,
      from: '2026-02-20',
      to: '2026-03-09',
      time: 'knowledge',
    });
    expect(frames.map(notesOf)).toEqual([
      [`${REFUNDS} 1/1`, `${SHIPPING} 1/1`],
      [`${REFUNDS} 1/1`, `${SHIPPING} 1/1`],
    ]);
  });
});

describe('later evidence never appears early', () => {
  // Worked out by hand from the lines of HARBOR_VAULTS, not from the reader's rules: what
  // may be shown from each day on, until the next.
  const [fifty, weekdays] = ['decision 1 stated', 'decision 1 stated'];
  const dispute = 'contradiction,decision 1 stated 1 inferred';
  const sync = ['harbor-refunds citation harbor-sync-2026-02-02'];
  const call = ['harbor-refunds citation harbor-call-2026-02-13'];
  const parcels = ['harbor-shipping citation harbor-sync-2026-02-02'];
  const disputed = 'harbor-shipping citation harbor-call-2026-02-13';
  const periods = {
    effective: [
      { from: '2026-01-28', notes: [], links: [] },
      { from: '2026-02-02', notes: [fifty, weekdays], links: [...sync, ...parcels] },
      {
        from: '2026-02-16',
        notes: ['supersedes 1 stated', weekdays],
        links: [...call, ...parcels],
      },
      {
        from: '2026-04-01',
        notes: ['supersedes 1 stated', dispute],
        links: [...call, disputed, ...parcels],
      },
    ],
    knowledge: [
      { from: '2026-01-28', notes: [], links: [] },
      { from: '2026-02-02', notes: [fifty], links: sync },
      { from: '2026-02-03', notes: [fifty, weekdays], links: [...sync, ...parcels] },
      {
        from: '2026-03-10',
        notes: ['decision,supersedes 2 stated', weekdays],
        links: [...call, ...sync, ...parcels],
      },
      {
        from: '2026-04-01',
        notes: ['decision,supersedes 2 stated', dispute],
        links: [
          ...call,
          ...sync,
          disputed,
          ...parcels,
          'harbor-shipping contradicts harbor-refunds',
        ],
      },
    ],
  };

  it.each(['effective', 'knowledge'] as const)('on any of 70 days, by %s', async (time) => {
    const server = new SyntheticServer(HARBOR_VAULTS);
    for (const day of daysFrom('2026-01-28', 70)) {
      const request = { ...HARBOR_YEAR, from: day, to: day, time };
      const { frames } = await readerFor(server, [HARBOR]).load(request);
      const frame = on(frames, day);
      const due = periods[time].filter((p) => p.from <= day).at(-1);
      const notes = frame.nodes.map(({ categories, prov }) => {
        const counts = Object.entries(prov).flatMap(([k, n]) =>
          Number(n) > 0 ? [`${String(n)} ${k}`] : [],
        );
        return `${categories.join()} ${counts.join(' ')}`;
      });
      expect({ day, notes, links: linksOf(frame.edges) }).toEqual({
        day,
        notes: due?.notes,
        links: due?.links,
      });
      expect(frame.sourceDates.filter((date) => date > day)).toEqual([]);
    }
  });

  it('keeps apart the links that a listing does not date', async () => {
    const { frames } = await harbor('effective');
    const frame = on(frames, '2026-02-16');
    // The server lists the dispute of 1 April on 16 February, as both notes have a line then.
    expect(linksOf(frame.undatedEdges)).toEqual([
      'harbor-refunds anchor pay',
      'harbor-refunds relates_to harbor-shipping',
      'harbor-shipping contradicts harbor-refunds',
    ]);
    expect(linksOf(frame.edges)).toEqual([
      'harbor-refunds citation harbor-call-2026-02-13',
      'harbor-shipping citation harbor-sync-2026-02-02',
    ]);
  });

  it('dates a link by the stamp of the line that carries it', async () => {
    const { frames } = await harbor('knowledge');
    const undated = ['harbor-refunds anchor pay', 'harbor-refunds relates_to harbor-shipping'];
    const march = on(frames, '2026-03-10');
    expect(linksOf(march.edges).join()).not.toContain('contradicts');
    expect(linksOf(march.undatedEdges)).toEqual(undated);
    const april = on(frames, '2026-04-01');
    expect(april.edges.find((e) => e.name === 'contradicts')?.since).toBe('2026-04-01');
    expect(linksOf(april.undatedEdges)).toEqual(undated);
  });

  it('counts each date of effect as a day on which something may have changed', async () => {
    // The first line was replaced from a day before its own start, so it never applies.
    const lines = [
      { id: 'x', date: '2026-03-01' },
      { id: 'y', date: '2026-02-01', supersedes: 'a.md#x' },
    ];
    const reader = readerFor(new SyntheticServer({ eng: [{ path: 'a.md', lines }] }), ['eng']);
    const range = { scope: { vaults: ['eng'] }, from: '2026-02-15', to: '2026-03-15' };
    const { frames, changes } = await reader.load({ ...range, time: 'effective' });
    expect(changes).toEqual({ days: 1, known: true });
    expect(frames.map((f) => [f.day, ...notesOf(f)])).toEqual([
      ['2026-02-15', 'a.md 1/1'],
      ['2026-03-01', 'a.md 1/1'],
      ['2026-03-15', 'a.md 1/1'],
    ]);
  });

  it('gives the dates of the whole scope by effect, of notes past the pages too', async () => {
    const eng = Array.from({ length: 201 }, (_, i) => ({
      path: `n${String(i).padStart(3, '0')}.md`,
      lines: [{ id: `n${String(i)}`, date: i < 200 ? '2026-11-01' : '2026-03-01' }],
    }));
    const { frames } = await readerFor(new SyntheticServer({ eng }), ['eng']).load({
      scope: { vaults: ['eng'] },
      from: '2026-04-01',
      to: '2026-04-01',
      time: 'effective',
      maxRequests: 4,
    });
    expect(frames).toMatchObject([{ state: 'part', nodes: [], sourceDates: ['2026-03-01'] }]);
    expect(frames[0]?.coverage[0]?.gaps).toEqual(['pages']);
  });

  it('takes no dated link on trust when the listing before the first date fails', async () => {
    const server = new SyntheticServer(HARBOR_VAULTS);
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.as_of === '2026-02-01') throw new Error('lost');
    };
    const { frames } = await readerFor(server, [HARBOR]).load({
      ...HARBOR_YEAR,
      from: '2026-02-16',
      time: 'effective',
    });
    expect(frames[0]?.nodes).toHaveLength(2);
    expect(frames.flatMap((f) => f.edges)).toEqual([]);
    expect(frames[0]?.undatedEdges).toHaveLength(5);
    expect(frames[0]).toMatchObject({ state: 'part', coverage: [{ gaps: ['failed'] }] });
  });

  it('shows a link by stamp only once the note at its far end counts too', async () => {
    const vaults = {
      eng: [
        {
          path: 'a.md',
          lines: [
            {
              id: 'a',
              written: '2026-02-01',
              date: '2026-02-01',
              links: [
                { name: 'depends_on', note: 'b.md' },
                { name: 'depends_on', note: 'c.md', vault: 'ops' },
              ],
            },
          ],
        },
        { path: 'b.md', lines: [{ id: 'b', written: '2026-03-01', date: '2026-01-01' }] },
      ],
      ops: [{ path: 'c.md', lines: [{ id: 'c', written: '2026-05-01', date: '2026-01-01' }] }],
    };
    const reader = readerFor(new SyntheticServer(vaults), ['eng', 'ops']);
    const request = { scope: { vaults: ['eng'] }, ...YEAR, time: 'knowledge' as const };
    const { frames } = await reader.load(request);
    // The note of the other vault was not read: nothing says that it was there by then.
    expect(
      ['2026-02-01', '2026-03-01'].map((day) => [
        linksOf(on(frames, day).edges),
        linksOf(on(frames, day).undatedEdges),
      ]),
    ).toEqual([
      [[], ['a depends_on c']],
      [['a depends_on b'], ['a depends_on c']],
    ]);
    const both = await reader.load({ ...request, scope: { vaults: ['eng', 'ops'] } });
    expect(linksOf(on(both.frames, '2026-03-01').edges)).toEqual(['a depends_on b']);
    expect(linksOf(on(both.frames, '2026-05-01').edges)).toEqual([
      'a depends_on b',
      'a depends_on c',
    ]);
  });

  it('says nothing of a day to come, by stamp', async () => {
    const { frames, changes } = await harbor('knowledge', '2026-03-01');
    expect(changes).toEqual({ days: 2, known: false });
    expect(frames.map((f) => [f.day, f.state])).toEqual([
      ['2026-01-01', 'whole'],
      ['2026-02-02', 'whole'],
      ['2026-02-03', 'whole'],
      ['2026-03-01', 'whole'],
      ['2026-12-31', 'missing'],
    ]);
    const last = on(frames, '2026-12-31');
    expect(last).toMatchObject({ nodes: [], edges: [], undatedEdges: [] });
    expect(last.coverage[0]?.gaps).toEqual(['future']);
  });
});

describe('lines that cannot be placed', () => {
  const vaults = (lines: SyntheticNote['lines']) => ({ eng: [{ path: 'a.md', lines }] });
  const load = (lines: SyntheticNote['lines'], from: string, to: string) =>
    readerFor(new SyntheticServer(vaults(lines)), ['eng']).load({
      scope: { vaults: ['eng'] },
      from,
      to,
      time: 'knowledge',
    });

  it('counts a line without a stamp in no frame, and says how many there are', async () => {
    const { frames } = await load([{ id: 'x', date: '2026-01-01' }], '2026-02-01', '2026-03-01');
    expect(frames[1]?.nodes).toEqual([]);
    expect(frames[1]?.absent.get(noteKey('eng', 'a.md'))).toBe('unplaced');
    expect(frames[1]?.coverage[0]).toMatchObject({ state: 'whole', unplacedLines: 1 });
  });

  it('counts a month’s stamp from the end of the month', async () => {
    const lines = [{ id: 'x', written: '2026-02', date: '2026-02-01' }];
    const { frames } = await load(lines, '2026-01-20', '2026-03-10');
    expect(frames.map((f) => [f.day, f.nodes.length, f.coverage[0]?.unplacedLines])).toEqual([
      ['2026-01-20', 0, 0],
      // From here on it cannot be told, so the frame is not the one before.
      ['2026-02-01', 0, 1],
      ['2026-02-28', 1, 0],
      ['2026-03-10', 1, 0],
    ]);
  });

  it('does not say whether a line ended by a replacement without a stamp still applied', async () => {
    const lines = [
      { id: 'x', written: '2026-01-01', date: '2026-01-01' },
      { id: 'y', date: '2026-02-01', supersedes: 'a.md#x' },
    ];
    const { frames, changes } = await load(lines, '2026-01-31', '2026-02-02');
    // Nor is the day that the replacement takes effect a day of change.
    expect(frames.map((f) => [f.day, f.nodes[0]?.applies, f.nodes[0]?.unclear])).toEqual([
      ['2026-01-31', 0, 1],
      ['2026-02-02', 0, 1],
    ]);
    expect(changes).toEqual({ days: 0, known: false });
  });

  it('does not date a replacement that it did not read', async () => {
    const [refunds] = HARBOR_VAULTS[HARBOR] ?? [];
    const [fifty, eighty] = refunds?.lines ?? [];
    if (!fifty || !eighty) throw new Error('the note has two lines');
    const server = new SyntheticServer({
      [HARBOR]: [
        { path: 'plans/a.md', lines: [fifty] },
        { path: 'reviews/b.md', lines: [{ ...eighty, supersedes: 'plans/a.md#limit-50' }] },
      ],
    });
    const { frames, changes } = await readerFor(server, [HARBOR]).load({
      scope: { vaults: [HARBOR], folder: 'plans' },
      ...YEAR,
      time: 'knowledge',
    });
    // The replacement starts on 16 February, and was written on 10 March.
    expect(frames.map((f) => f.day)).toEqual(['2026-01-01', '2026-02-02', '2026-12-31']);
    expect(frames.map((f) => f.nodes[0]?.unclear)).toEqual([undefined, 1, 1]);
    expect(changes).toEqual({ days: 1, known: false });
  });

  it('orders a month’s stamp among days by its last day', async () => {
    const links = [{ repo: 'r' }];
    const { frames } = await load(
      [
        { id: 'x', written: '2026-02', date: '2026-02-01', links },
        { id: 'y', written: '2026-02-02', date: '2026-02-02', links },
      ],
      '2026-02-02',
      '2026-03-01',
    );
    const last = on(frames, '2026-03-01');
    expect(last.edges.map((e) => e.since)).toEqual(['2026-02-02']);
    expect(last.nodes[0]?.stamps).toEqual(['2026-02-02', '2026-02']);
    expect(last.sourceDates).toEqual(['2026-02-02', '2026-02']);
  });

  it('keeps an end that the line gives itself, though a replacement starts before it', async () => {
    const effective = { from: '2026-01-01', to: '2026-07-01' };
    const lines = [
      { id: 'x', written: '2026-01-01', date: '2026-01-01', effective },
      { id: 'y', written: '2026-03-10', date: '2026-02-01', supersedes: 'a.md#x' },
    ];
    const { frames } = await load(lines, '2026-01-05', '2026-12-31');
    expect(frames.map((f) => [f.day, f.nodes[0]?.applyingIds])).toEqual([
      ['2026-01-05', ['x']],
      ['2026-03-10', ['x', 'y']],
      ['2026-07-01', ['y']],
      ['2026-12-31', ['y']],
    ]);
  });

  it('ends a line on the start of a replacement that was written before it', async () => {
    const lines = [
      { id: 'x', written: '2026-01-01', date: '2026-01-01' },
      {
        id: 'y',
        written: '2026-02-01',
        date: '2026-02-01',
        effective: { from: '2026-03-01' },
        supersedes: 'a.md#x',
      },
    ];
    const { frames } = await load(lines, '2026-01-05', '2026-12-31');
    expect(frames.map((f) => [f.day, f.nodes[0]?.applyingIds])).toEqual([
      ['2026-01-05', ['x']],
      ['2026-02-01', ['x']],
      ['2026-03-01', ['y']],
      ['2026-12-31', ['y']],
    ]);
  });

  it('knows the day on which a line ends by itself', async () => {
    const effective = { from: '2026-01-01', to: '2026-01-10' };
    const line = { id: 'x', written: '2026-01-01', date: '2026-01-01', effective };
    const { frames, changes } = await load([line], '2026-01-05', '2026-02-01');
    expect(frames.map((f) => [f.day, f.nodes[0]?.applies, f.nodes[0]?.unclear])).toEqual([
      ['2026-01-05', 1, 0],
      ['2026-01-10', 0, 0],
      ['2026-02-01', 0, 0],
    ]);
    expect(changes).toEqual({ days: 1, known: true });
  });

  it('does not know on which day a line without a stamp came', async () => {
    const lines = [{ id: 'x', date: '2026-01-01' }];
    const { frames, changes } = await load(lines, '2026-01-05', '2026-02-01');
    expect(frames.map((f) => f.coverage[0]?.unplacedLines)).toEqual([1, 1]);
    expect(changes).toEqual({ days: 0, known: false });
  });

  it('keeps an end that the line gives itself, whatever replaces it later', async () => {
    const lines = [
      {
        id: 'x',
        written: '2026-01-01',
        date: '2026-01-01',
        effective: { from: '2026-01-01', to: '2026-01-10' },
      },
      { id: 'y', written: '2026-03-01', date: '2026-03-01', supersedes: 'a.md#x' },
    ];
    const { frames } = await load(lines, '2026-01-05', '2026-02-01');
    expect(frames.map((f) => [f.day, f.nodes[0]?.applies])).toEqual([
      ['2026-01-05', 1],
      ['2026-01-10', 0],
      ['2026-02-01', 0],
    ]);
  });
});

describe('periods', () => {
  const note = (path: string, day: string): SyntheticNote => ({
    path,
    lines: [{ id: path, written: day, date: day }],
  });

  it.each(['effective', 'knowledge'] as const)(
    'puts changes of one day in one frame, by %s',
    async (time) => {
      const eng = ['c.md', 'a.md', 'b.md'].map((path) => note(path, '2026-05-05'));
      const { frames, changes } = await readerFor(new SyntheticServer({ eng }), ['eng']).load({
        scope: { vaults: ['eng'] },
        ...YEAR,
        time,
      });
      expect(frames.map((f) => [f.day, f.nodes.map((n) => n.path)])).toEqual([
        ['2026-01-01', []],
        ['2026-05-05', ['a.md', 'b.md', 'c.md']],
        ['2026-12-31', ['a.md', 'b.md', 'c.md']],
      ]);
      expect(changes).toEqual({ days: 1, known: true });
    },
  );

  it.each(['effective', 'knowledge'] as const)(
    'spends two frames on an empty period, and shows that it was read, by %s',
    async (time) => {
      const eng = [note('a.md', '2026-11-01')];
      const { frames } = await readerFor(new SyntheticServer({ eng }), ['eng']).load({
        scope: { vaults: ['eng'] },
        from: '2026-01-01',
        to: '2026-10-01',
        time,
      });
      expect(frames.map((f) => [f.day, f.state, f.nodes.length])).toEqual([
        ['2026-01-01', 'whole', 0],
        ['2026-10-01', 'whole', 0],
      ]);
      expect(frames[0]?.absent.get(noteKey('eng', 'a.md'))).toBe('no-evidence');
    },
  );
});
