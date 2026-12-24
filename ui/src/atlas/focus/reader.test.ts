import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { NoteLoc, SearchResult } from '../../api/generated';
import { EMPTY_STATE, type SearchState } from '../../search/grammar';
import {
  CONTEXT_CAP,
  FocusReader,
  HITS_STEP,
  IN_FLIGHT,
  OWN_CAP,
  type Taken,
  type Wanted,
} from './reader';
import { FakeMemory, anchorOf, threeHits, type FakeNote } from './testing';
import { connectionsOf, countLine, restWord, roleOf } from './words';

const FIRST: Wanted = { hits: HITS_STEP, more: {} };
const asked = (over: Partial<SearchState> = {}): SearchState => ({
  ...EMPTY_STATE,
  scope: ['notes'],
  q: 'retry budget',
  ...over,
});

/** Readings of one search, one after the other, each keeping what the last one showed. */
function reading(memory: FakeMemory, over: Partial<SearchState> = {}, day: string | null = null) {
  const state = asked({ ...over, ...(day ? { as_of: day } : {}) });
  let taken: Taken = [];
  return async (wanted = FIRST) => {
    const reader = new FocusReader(memory as never, state, day, taken);
    const answer = await reader.load(wanted, new AbortController().signal);
    taken = answer.taken;
    return answer;
  };
}

const titles = (answer: Awaited<ReturnType<FocusReader['load']>>, kind: string) =>
  answer.nodes.filter((n) => n.kind === kind).map((n) => n.title);

/** A hit with `n` notes of its own that relate to it. */
function hub(n: number): FakeNote[] {
  return [
    { path: 'hub.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
    ...Array.from({ length: n }, (_, i): FakeNote => ({
      path: `n/${String(i).padStart(3, '0')}.md`,
      title: `Neighbour ${i}`,
      lines: [{ text: 'other words', provenance: i % 2 ? 'hunch' : 'stated' }],
      relations: [['depends_on', 'Hub']],
    })),
  ];
}

describe('the three notes of issue 564', () => {
  it('keep the place of a matching line that has no id, as in a source', async () => {
    const memory = new FakeMemory(threeHits());
    const withoutIds = {
      call: async (tool: string, args: never) => {
        const answer = (await memory.call(tool as 'search', args)) as SearchResult;
        if (tool !== 'search') return answer;
        const hits = answer.hits?.map((hit) => {
          const { vault, note, checksum, lines } = hit.loc as NoteLoc;
          return { ...hit, loc: { vault, note, checksum, lines }, line: undefined };
        });
        return { ...answer, hits };
      },
    };
    const reader = new FocusReader(withoutIds as never, asked(), null, []);
    const { nodes } = await reader.load(FIRST, new AbortController().signal);
    const match = nodes.find((n) => n.kind === 'match');
    expect(match?.lines[0]?.id).toBeUndefined();
    expect(match?.lines[0]?.at).toMatch(/^\d+\.0{8}$/);
  });

  it('shows the matches, one shared source, the code link, and nothing else', async () => {
    const memory = new FakeMemory(threeHits());
    const answer = await reading(memory)();
    expect(titles(answer, 'match')).toEqual([
      'Client retries',
      'Gateway limits',
      'Batch import rules',
    ]);
    expect(titles(answer, 'source')).toEqual(['Outage review']);
    expect(titles(answer, 'code')).toEqual(['spend_budget']);
    expect(titles(answer, 'context')).toEqual([]);
    const source = connectionsOf(answer, memory.key('Outage review'));
    expect(source.map((c) => [c.other.title, c.text, c.outward])).toEqual([
      ['Client retries', 'cites this', false],
      ['Gateway limits', 'cites this', false],
    ]);
    expect(connectionsOf(answer, memory.key('Batch import rules'))).toEqual([]);
    expect(answer.edges).toHaveLength(3);
    expect(countLine(answer)).toBe('3 matching notes');
  });

  it('asks only about the matches, never more than a few calls at once', async () => {
    const memory = new FakeMemory(threeHits());
    await reading(memory)();
    expect(memory.count('search')).toBe(1);
    expect(memory.count('links')).toBe(3);
    expect(memory.count('read')).toBe(4);
    expect(memory.peak).toBeLessThanOrEqual(IN_FLIGHT);
  });
});

describe('what is beside the matches', () => {
  it('is bounded, counts the rest, and shows more of one match when asked', async () => {
    const memory = new FakeMemory(hub(20));
    const load = reading(memory);
    const answer = await load();
    const key = memory.key('Hub');
    expect(titles(answer, 'context')).toHaveLength(OWN_CAP);
    expect(answer.rest[key]).toEqual({ count: 20 - OWN_CAP, exact: true, more: false });
    const more = await load({ hits: HITS_STEP, more: { [key]: 6 } });
    expect(titles(more, 'context')).toHaveLength(OWN_CAP + 6);
    expect(more.rest[key]?.count).toBe(20 - OWN_CAP - 6);
    // What was shown keeps its place.
    expect(more.nodes.slice(0, answer.nodes.length)).toEqual(answer.nodes);
  });

  it('puts evidence that matches share before what only one has', async () => {
    const notes = hub(30);
    notes.push(
      { path: 'second.md', title: 'Second', lines: [{ text: 'retry budget', cites: ['Log'] }] },
      { path: 'z/log.md', title: 'Log', lines: [] },
    );
    notes[0]?.lines.push({ text: 'see', cites: ['Log'] });
    const answer = await reading(new FakeMemory(notes))();
    expect(answer.nodes.find((n) => n.kind !== 'match')?.title).toBe('Log');
  });

  it('never passes its whole cap, however many matches have neighbours', async () => {
    const notes = Array.from({ length: 10 }, (_, i) => i).flatMap((i): FakeNote[] => [
      { path: `m${i}.md`, title: `Match ${i}`, lines: [{ text: 'retry budget' }] },
      ...[0, 1, 2].map((j): FakeNote => ({
        path: `c${i}-${j}.md`,
        title: `C${i}-${j}`,
        lines: [{ text: 'x' }],
        relations: [['uses', `Match ${i}`]],
      })),
    ]);
    const answer = await reading(new FakeMemory(notes))();
    expect(titles(answer, 'context')).toHaveLength(CONTEXT_CAP);
    const rest = Object.values(answer.rest).reduce((sum, r) => sum + r.count, 0);
    expect(rest).toBe(30 - CONTEXT_CAP);
  });

  it('passes the facets too: a filter hides a neighbour as it hides a match', async () => {
    const answer = await reading(new FakeMemory(hub(4)), { prov: ['stated'] })();
    expect(titles(answer, 'context')).toEqual(['Neighbour 0', 'Neighbour 2']);
    expect(answer.rest).toEqual({});
    const many = await reading(new FakeMemory(hub(40)), { prov: ['stated'] })();
    // Not read yet, so how many of them pass is not known, and it says so.
    expect(Object.values(many.rest)[0]?.exact).toBe(false);
  });

  it('stays in the vaults and the folder asked for', async () => {
    const notes = hub(1);
    notes.push({
      vault: 'team/pay',
      path: 'a.md',
      title: 'Elsewhere',
      lines: [{ text: 'x' }],
      relations: [['uses', 'Hub']],
    });
    expect(titles(await reading(new FakeMemory(notes))(), 'context')).toContain('Elsewhere');
    const org = await reading(new FakeMemory(notes), { vault: ['org'] })();
    expect(titles(org, 'context')).toEqual(['Neighbour 0']);
    expect(org.rest).toEqual({});
    // Nor a source it cites there, though a folder does not hide the evidence of a match.
    notes.push(
      { vault: 'team/pay', path: 'sources/pay.md', title: 'Pay log', lines: [] },
      { path: 'sources/org.md', title: 'Org log', lines: [] },
    );
    notes[0]?.lines.push({ text: 'see', cites: ['Pay log', 'Org log'] });
    const cited = await reading(new FakeMemory(notes), { path: '*.md', vault: ['org'] })();
    expect(titles(cited, 'source')).toEqual(['Org log']);
    expect(cited.rest).toEqual({});
    const folder = await reading(new FakeMemory(notes), { path: '*.md', vault: ['org'] })();
    expect(titles(folder, 'context')).toEqual([]);
  });

  it('leaves out a neighbour that can no longer be read, without naming or counting it', async () => {
    const memory = new FakeMemory(hub(2));
    memory.before = (tool, args) => {
      if (tool === 'read' && args['note'] === 'n/000.md')
        throw new ApiError(404, 'not_found', 'no such note');
    };
    const answer = await reading(memory)();
    expect(titles(answer, 'context')).toEqual(['Neighbour 1']);
    expect(answer.failed).toBeNull();
    expect(JSON.stringify(answer)).not.toContain('n/000');
    expect(answer.rest).toEqual({});
  });
});

describe('a past day', () => {
  const notes = (): FakeNote[] => [
    {
      path: 'a.md',
      title: 'A',
      lines: [
        { text: 'retry budget', from: '2026-01-01' },
        { text: 'later', cites: ['Log'], anchors: [anchorOf('late')], from: '2026-06-01' },
      ],
    },
    {
      path: 'b.md',
      title: 'B',
      lines: [{ text: 'x', from: '2026-01-01' }],
      relations: [['uses', 'A']],
    },
    {
      path: 'c.md',
      title: 'C',
      lines: [{ text: 'x', from: '2026-06-01' }],
      relations: [['uses', 'A']],
    },
    { path: 'd.md', title: 'D', lines: [{ text: 'undated' }], relations: [['uses', 'A']] },
    { path: 'log.md', title: 'Log', lines: [] },
  ];

  it('shows only the connections whose lines held then', async () => {
    const then = await reading(new FakeMemory(notes()), {}, '2026-03-01')();
    expect(then.nodes.map((n) => n.title)).toEqual(['A', 'B']);
    // Room for all of them: D is undated, and holds on no past day.
    const memory = new FakeMemory(notes());
    const wanted = { hits: HITS_STEP, more: { [memory.key('A')]: 6 } };
    const later = await reading(memory, {}, '2026-07-01')(wanted);
    expect(later.nodes.map((n) => n.title).sort()).toEqual(['A', 'B', 'C', 'Log', 'late']);
  });

  it('asks the server for that day', async () => {
    const memory = new FakeMemory(notes());
    await reading(memory, {}, '2026-03-01')();
    expect(memory.calls[0]?.args).toMatchObject({ as_of: '2026-03-01', scope: ['notes'] });
  });
});

describe('more results than fit', () => {
  const many = (n: number): FakeNote[] =>
    Array.from({ length: n }, (_, i) => ({
      path: `m/${String(i).padStart(3, '0')}.md`,
      title: `M${i}`,
      lines: [{ text: 'retry budget' }],
    }));

  it('says how many there are, and shows the next ones after those shown', async () => {
    const load = reading(new FakeMemory(many(30)));
    const first = await load();
    expect(countLine(first)).toBe('Showing 12 of 30 matching notes');
    const next = await load({ hits: 24, more: {} });
    expect(titles(next, 'match').slice(0, 12)).toEqual(titles(first, 'match'));
    expect(countLine(next)).toBe('Showing 24 of 30 matching notes');
  });

  it('says when it does not know how many', async () => {
    const answer = await reading(new FakeMemory(many(80)))();
    expect(countLine(answer)).toBe('Showing 12 of 50 or more matching notes');
  });

  it('starts again, once, when the listing expired between two pages', async () => {
    const memory = new FakeMemory(many(80));
    const load = reading(memory);
    await load();
    let refused = 0;
    memory.before = (_tool, args) => {
      if (args['cursor'] && refused++ === 0) throw new ApiError(409, 'cursor_expired', 'moved');
    };
    const answer = await load({ hits: 60, more: {} });
    expect(titles(answer, 'match')).toHaveLength(60);
    expect(new Set(answer.nodes.map((n) => n.key)).size).toBe(answer.nodes.length);
  });
});

describe('what was found in review', () => {
  it('shows evidence more than twelve notes share, when asked for more', async () => {
    const logs = Array.from({ length: 13 }, (_, i) => `Log ${i}`);
    const memory = new FakeMemory([
      { path: 'a.md', title: 'A', lines: [{ text: 'retry budget', cites: logs }] },
      { path: 'b.md', title: 'B', lines: [{ text: 'retry budget', cites: logs }] },
      ...logs.map((title, i): FakeNote => ({ path: `sources/${i}.md`, title, lines: [] })),
    ]);
    const load = reading(memory);
    const first = await load();
    expect(titles(first, 'source')).toHaveLength(12);
    expect(first.rest[memory.key('A')]?.count).toBe(1);
    const more = await load({ hits: HITS_STEP, more: { [memory.key('A')]: 6 } });
    expect(titles(more, 'source')).toHaveLength(13);
    expect(more.rest).toEqual({});
  });

  it('adds to one match without taking from the others', async () => {
    const memory = new FakeMemory(
      [0, 1, 2, 3].flatMap((i): FakeNote[] => [
        { path: `m${i}.md`, title: `Match ${i}`, lines: [{ text: 'retry budget' }] },
        ...Array.from({ length: i === 0 ? 9 : 3 }, (_, j): FakeNote => ({
          path: `c${i}-${j}.md`,
          title: `C${i}-${j}`,
          lines: [{ text: 'x' }],
          relations: [['uses', `Match ${i}`]],
        })),
      ]),
    );
    const load = reading(memory);
    const first = await load();
    expect(titles(first, 'context')).toHaveLength(12);
    const more = await load({ hits: HITS_STEP, more: { [memory.key('Match 0')]: 6 } });
    expect(titles(more, 'context')).toHaveLength(18);
    expect(more.nodes.slice(0, first.nodes.length)).toEqual(first.nodes);
  });

  it('reads on past the links the server lists at first, and says there are more', async () => {
    const memory = new FakeMemory(hub(300));
    const load = reading(memory);
    const key = memory.key('Hub');
    const first = await load();
    expect(first.rest[key]).toEqual({ count: 197, exact: true, more: true });
    expect(restWord(first.rest[key] ?? { count: 0, exact: true, more: false })).toBe(
      '197 or more connections',
    );
    const all = await load({ hits: HITS_STEP, more: { [key]: 297 } });
    expect(titles(all, 'context')).toHaveLength(300);
    expect(all.rest).toEqual({});
  });

  it('forgets what it read when the listing starts again: a vault may be closed since', async () => {
    const memory = new FakeMemory([
      {
        path: 'a.md',
        title: 'A',
        lines: [{ text: 'retry budget', cites: ['Pay log'] }],
      },
      { vault: 'team/pay', path: 'sources/pay.md', title: 'Pay log', lines: [] },
      ...Array.from({ length: 80 }, (_, i): FakeNote => ({
        path: `m/${i}.md`,
        title: `M${i}`,
        lines: [{ text: 'retry budget' }],
      })),
    ]);
    const load = reading(memory);
    expect(titles(await load(), 'source')).toEqual(['Pay log']);
    memory.closed.add('team/pay');
    let refused = 0;
    memory.before = (_tool, args) => {
      if (args['cursor'] && refused++ === 0) throw new ApiError(410, 'cursor_expired', 'moved');
    };
    const after = await load({ hits: 60, more: {} });
    expect(titles(after, 'match')).toHaveLength(60);
    expect(titles(after, 'source')).toEqual([]);
    expect(JSON.stringify(after)).not.toContain('pay');
  });

  it('gives the place of a match deleted since to the next one', async () => {
    const memory = new FakeMemory(threeHits());
    memory.before = (tool) => {
      if (tool === 'read' && memory.notes.some((n) => n.title === 'Gateway limits'))
        memory.remove('Gateway limits');
    };
    const answer = await reading(memory)({ hits: 2, more: {} });
    expect(titles(answer, 'match')).toEqual(['Client retries', 'Batch import rules']);
    expect(answer.matched).toBe(2);
    expect(answer.failed).toBeNull();
  });

  it('shows no evidence of a line the filters hide', async () => {
    const notes = (provenance: 'stated' | 'inferred'): FakeNote[] => [
      {
        path: 'a.md',
        title: 'A',
        lines: [
          { text: 'retry budget' },
          { text: 'other', cites: ['Log'], anchors: [anchorOf('spend')], provenance },
        ],
      },
      { path: 'sources/log.md', title: 'Log', lines: [] },
    ];
    const hidden = await reading(new FakeMemory(notes('inferred')), { prov: ['stated'] })();
    expect(hidden.nodes.map((n) => n.title)).toEqual(['A']);
    expect(hidden.rest).toEqual({});
    const stated = await reading(new FakeMemory(notes('stated')), { prov: ['stated'] })();
    expect(stated.nodes.map((n) => n.title)).toEqual(['A', 'Log', 'spend']);
  });

  it('does not take a link that names no line to have held on a past day', async () => {
    const memory = new FakeMemory([
      {
        path: 'a.md',
        title: 'A',
        lines: [
          { text: 'retry budget', from: '2026-01-01' },
          {
            text: 'later',
            from: '2026-06-01',
            cites: ['Log'],
            anchors: [anchorOf('late')],
            unnamed: true,
          },
        ],
      },
      { path: 'sources/log.md', title: 'Log', lines: [] },
    ]);
    const then = await reading(memory, {}, '2026-03-01')();
    expect(then.nodes.map((n) => n.title)).toEqual(['A']);
    expect((await reading(memory)()).nodes).toHaveLength(3);
  });
});

describe('evidence that does not hold', () => {
  const log = (i: number): FakeNote => ({
    path: `sources/${String(i).padStart(2, '0')}.md`,
    title: `Log ${i}`,
    lines: [],
  });

  it('leaves the map with the vault it is in, though nothing else changed', async () => {
    const memory = new FakeMemory([
      { path: 'a.md', title: 'A', lines: [{ text: 'retry budget', cites: ['Pay log'] }] },
      { vault: 'team/pay', path: 'sources/pay.md', title: 'Pay log', lines: [] },
      ...Array.from({ length: 19 }, (_, i): FakeNote => ({
        path: `m/${i}.md`,
        title: `M${i}`,
        lines: [{ text: 'retry budget' }],
      })),
    ]);
    const load = reading(memory);
    expect(titles(await load(), 'source')).toEqual(['Pay log']);
    memory.closed.add('team/pay');
    const after = await load({ hits: 24, more: {} });
    expect(titles(after, 'match')).toHaveLength(20);
    expect(JSON.stringify(after.nodes)).not.toContain('pay');
  });

  it('is dropped when the links are listed again without it', async () => {
    const day = '2026-03-01';
    const notes: FakeNote[] = [
      {
        path: 'a.md',
        title: 'A',
        lines: [
          { text: 'retry budget', from: '2026-01-01', cites: ['Log 0'] },
          { text: 'later', from: '2026-06-01', cites: ['Log 0'] },
        ],
      },
      log(0),
      {
        path: 'c.md',
        title: 'C',
        lines: [
          { text: 'x', from: '2026-01-01', cites: ['A'] },
          { text: 'later', from: '2026-06-01', cites: ['A'] },
        ],
      },
      ...Array.from({ length: 230 }, (_, i): FakeNote => ({
        path: `n/${String(i).padStart(3, '0')}.md`,
        title: `N${i}`,
        lines: [{ text: 'x', from: '2026-01-01' }],
        relations: [['uses', 'A']],
      })),
    ];
    const memory = new FakeMemory(notes);
    let expired = 0;
    memory.before = (tool, args) => {
      if (tool !== 'links' || !args['cursor'] || expired++ > 0) return;
      // Written over since: only the later lines cite now.
      delete notes[0]?.lines[0]?.cites;
      delete notes[2]?.lines[0]?.cites;
      throw new ApiError(410, 'cursor_expired', 'moved');
    };
    const answer = await reading(
      memory,
      {},
      day,
    )({
      hits: HITS_STEP,
      more: { [memory.key('A')]: 220 },
    });
    expect(expired).toBeGreaterThan(0);
    expect(titles(answer, 'source')).toEqual([]);
    expect(titles(answer, 'context')).not.toContain('C');
    expect(answer.notices).toContain('The memory changed while it was read, so it was read again.');
  });

  it('does not make a source of a note the filters hide', async () => {
    const answer = await reading(
      new FakeMemory([
        {
          path: 'a.md',
          title: 'A',
          lines: [{ text: 'retry budget' }, { text: 'x', cites: ['B'], provenance: 'inferred' }],
          relations: [['uses', 'B']],
        },
        { path: 'b.md', title: 'B', lines: [{ text: 'x', provenance: 'inferred' }] },
      ]),
      { prov: ['stated'] },
    )();
    expect(answer.nodes.map((n) => n.title)).toEqual(['A']);
  });

  it('takes no place from the evidence that does', async () => {
    const all = Array.from({ length: 13 }, (_, i) => i);
    const answer = await reading(
      new FakeMemory([
        {
          path: 'a.md',
          title: 'A',
          lines: [{ text: 'retry budget', from: '2026-01-01', cites: all.map((i) => `Log ${i}`) }],
        },
        {
          path: 'b.md',
          title: 'B',
          lines: [
            { text: 'retry budget', from: '2026-01-01', cites: ['Log 12'] },
            { text: 'x', from: '2026-06-01', cites: all.slice(0, 12).map((i) => `Log ${i}`) },
          ],
        },
        ...all.map(log),
      ]),
      {},
      '2026-03-01',
    )();
    expect(titles(answer, 'source')).toEqual(['Log 12', 'Log 0', 'Log 1', 'Log 2']);
  });

  it('is weighed again when a note is found to connect to fewer matches than it seemed', async () => {
    // Eight notes cite both matches, but B only on lines of a later day.
    const answer = await reading(
      new FakeMemory([
        { path: 'a.md', title: 'A', lines: [{ text: 'retry budget', from: '2026-01-01' }] },
        { path: 'b.md', title: 'B', lines: [{ text: 'retry budget', from: '2026-01-01' }] },
        ...Array.from({ length: 8 }, (_, i): FakeNote => ({
          path: `c${i}.md`,
          title: `C${i}`,
          lines: [
            { text: 'x', from: '2026-01-01', cites: ['A'] },
            { text: 'x', from: '2026-06-01', cites: ['B'] },
          ],
        })),
      ]),
      {},
      '2026-03-01',
    )();
    expect(titles(answer, 'context')).toHaveLength(OWN_CAP);
    expect(Object.values(answer.rest).map((r) => r.count)).toEqual([8 - OWN_CAP]);
  });

  it('may be missing from a note too long to read whole, which is said', async () => {
    const notes: FakeNote[] = [
      {
        path: 'a.md',
        title: 'A',
        lines: [
          { text: 'retry budget', from: '2026-01-01' },
          { text: 'x', from: '2026-01-01', cites: ['Log 0'] },
        ],
      },
      log(0),
    ];
    const memory = new FakeMemory(notes);
    memory.longest = 1;
    const then = await reading(memory, {}, '2026-03-01')();
    expect(then.notices.join()).toContain('lines of A were read');
    // Now needs no line to tell by.
    const now = await reading(memory)();
    expect(titles(now, 'source')).toEqual(['Log 0']);
    expect(now.notices).toEqual([]);
  });
});

describe('a memory that changes while it is read', () => {
  /** A note with more links than one page of them, and a match in a vault of its own. */
  const hub = (neighbours: number): FakeNote[] => [
    { path: 'hub.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
    { vault: 'team/pay', path: 'pay.md', title: 'Pay', lines: [{ text: 'retry budget' }] },
    ...Array.from({ length: neighbours }, (_, i): FakeNote => ({
      path: `n/${String(i).padStart(4, '0')}.md`,
      title: `N${i}`,
      lines: [{ text: 'x' }],
      relations: [['uses', 'Hub']],
    })),
  ];
  const more = (memory: FakeMemory) => ({ hits: HITS_STEP, more: { [memory.key('Hub')]: 210 } });

  it('is read again whole when a page of links expired: a vault may be closed since', async () => {
    const memory = new FakeMemory(hub(230));
    memory.before = (tool, args) => {
      if (tool !== 'links' || !args['cursor'] || memory.closed.size > 0) return;
      memory.closed.add('team/pay');
      throw new ApiError(410, 'cursor_expired', 'moved');
    };
    const answer = await reading(memory)(more(memory));
    expect(titles(answer, 'match')).toEqual(['Hub']);
    expect(titles(answer, 'context').length).toBeGreaterThan(200);
    expect(JSON.stringify(answer)).not.toContain('pay');
  });

  it('loses a match that is closed between two pages of its links', async () => {
    const memory = new FakeMemory(hub(230));
    const wanted = more(memory);
    memory.before = (tool, args) => {
      if (tool !== 'links' || !args['cursor']) return;
      memory.closed.add('org');
      throw new ApiError(404, 'not_found', 'no such note');
    };
    const answer = await reading(memory)(wanted);
    expect(answer.nodes.map((n) => n.title)).toEqual(['Pay']);
  });

  it('gives up after a few times, and never holds what was read before', async () => {
    const memory = new FakeMemory(hub(230));
    memory.before = (tool, args) => {
      if (tool === 'links' && args['cursor']) throw new ApiError(404, 'not_found', 'no such note');
    };
    await expect(reading(memory)(more(memory))).rejects.toMatchObject({ code: 'not_found' });
    expect(memory.count('search')).toBe(3);
  });

  it('is read to the last of many connections, when asked for', async () => {
    const memory = new FakeMemory(hub(1201));
    const answer = await reading(memory)({
      hits: HITS_STEP,
      more: { [memory.key('Hub')]: 1200 },
    });
    expect(titles(answer, 'context')).toHaveLength(1201);
    expect(answer.rest).toEqual({});
  });
});

describe('what was read before the memory changed', () => {
  const pay = (path: string, more: Partial<FakeNote> = {}): FakeNote => ({
    vault: 'team/pay',
    path,
    title: 'Pay',
    lines: [{ text: 'retry budget' }],
    ...more,
  });
  const plain = (n: number): FakeNote[] =>
    Array.from({ length: n }, (_, i) => ({
      path: `m/${String(i).padStart(2, '0')}.md`,
      title: `M${i}`,
      lines: [{ text: 'retry budget' }],
    }));

  it('is not answered with, though the listing expires each time', async () => {
    const memory = new FakeMemory([
      { path: 'hub.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      pay('pay.md'),
      ...Array.from({ length: 230 }, (_, i): FakeNote => ({
        path: `n/${i}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'Hub']],
      })),
    ]);
    let expired = 0;
    memory.before = (tool, args) => {
      if (tool !== 'links' || !args['cursor']) return;
      expired += 1;
      if (expired === 3) memory.closed.add('team/pay');
      throw new ApiError(410, 'cursor_expired', 'moved');
    };
    const wanted = { hits: HITS_STEP, more: { [memory.key('Hub')]: 210 } };
    const before = await reading(memory)();
    const reader = new FocusReader(memory as never, asked({}), null, before.taken);
    const signal = new AbortController().signal;
    await expect(reader.load(wanted, signal)).rejects.toMatchObject({ code: 'cursor_expired' });
    expect(expired).toBe(3);
    // Nor does having read it vouch for the answer before.
    expect(titles(before, 'match')).toContain('Pay');
    expect(await reader.lost(before, signal, () => undefined)).toBe(true);
  });

  it('is not counted when a match is closed that only a neighbour led to', async () => {
    const memory = new FakeMemory([
      ...plain(12).map((n, i): FakeNote => (i === 0 ? { ...n, relations: [['uses', 'Pay']] } : n)),
      pay('pay.md'),
    ]);
    memory.before = (tool, args) => {
      if (tool === 'read' && args['vault'] === 'team/pay') memory.closed.add('team/pay');
    };
    const answer = await reading(memory)();
    expect(countLine(answer)).toBe('12 matching notes');
    expect(answer.moreMatches).toBe(false);
  });

  it('asks nothing more once it is given up', async () => {
    const memory = new FakeMemory(plain(4));
    memory.deaf = true;
    const held: Array<() => void> = [];
    let first = true;
    memory.before = (tool) => {
      if (tool !== 'read') return;
      if (first) {
        first = false;
        memory.remove('M0');
        return;
      }
      if (held.length < 3) return new Promise<void>((resolve) => held.push(resolve));
    };
    const answer = await reading(memory)();
    expect(titles(answer, 'match')).toEqual(['M1', 'M2', 'M3']);
    expect(memory.count('links')).toBe(3);
    // The three calls of the reading given up come back at last.
    for (const release of held) release();
    await new Promise((resolve) => setTimeout(resolve, 5));
    expect(held).toHaveLength(3);
    expect(memory.count('links')).toBe(3);
  });

  it('is known lost though the try that found it out was given up', async () => {
    const memory = new FakeMemory([...plain(2), pay('pay.md')]);
    const before = await reading(memory)();
    const signal = new AbortController().signal;
    memory.before = (tool, args) => {
      if (tool === 'read' && args['vault'] === 'team/pay')
        throw new ApiError(404, 'not_found', 'no such note');
      if (tool === 'search' && memory.count('search') > 2)
        throw new ApiError(503, 'refused', 'busy', undefined, undefined, 30);
    };
    const reader = new FocusReader(memory as never, asked({}), null, before.taken);
    await expect(reader.load(FIRST, signal)).rejects.toMatchObject({ status: 503 });
    const reads = memory.count('read');
    expect(await reader.lost(before, signal, () => undefined)).toBe(true);
    // And nothing was asked of a server that wants time.
    expect(memory.count('read')).toBe(reads);
  });

  it('is known lost though it was only a later page of its links that said so', async () => {
    const memory = new FakeMemory(hub(230));
    const before = await reading(memory)();
    const signal = new AbortController().signal;
    let found = false;
    memory.before = (tool, args) => {
      if (tool === 'links' && args['cursor']) {
        found = true;
        throw new ApiError(404, 'not_found', 'no such note');
      }
      if (tool === 'search' && found)
        throw new ApiError(503, 'refused', 'busy', undefined, undefined, 30);
    };
    const reader = new FocusReader(memory as never, asked({}), null, before.taken);
    const wanted = { hits: HITS_STEP, more: { [memory.key('Hub')]: 210 } };
    await expect(reader.load(wanted, signal)).rejects.toMatchObject({ status: 503 });
    expect(found).toBe(true);
    expect(await reader.lost(before, signal, () => undefined)).toBe(true);
  });

  it('does not come back with a later page of the search', async () => {
    // Fifty hits are a page: eleven notes of one line, and 41 lines of a note that is gone.
    const memory = new FakeMemory([
      ...plain(11),
      {
        path: 'z.md',
        title: 'Gone',
        lines: Array.from({ length: 41 }, () => ({ text: 'retry budget' })),
      },
    ]);
    memory.before = (tool, args) => {
      if (tool === 'read' && args['note'] === 'z.md')
        throw new ApiError(404, 'not_found', 'no such note');
    };
    const answer = await reading(memory)();
    expect(memory.calls.some((c) => c.tool === 'search' && c.args['cursor'])).toBe(true);
    expect(titles(answer, 'match')).toHaveLength(11);
    expect(answer.matched).toBe(11);
  });

  it('is found out by looking for each note, which stops at a wait', async () => {
    const memory = new FakeMemory(threeHits());
    const signal = new AbortController().signal;
    const waits: ApiError[] = [];
    const lost = async () => {
      const answer = await reading(memory)();
      memory.before = (tool) => {
        if (tool === 'search') throw new ApiError(500, 'internal', 'broken');
        if (tool === 'read') throw new ApiError(429, 'refused', 'later', undefined, undefined, 60);
      };
      const reader = new FocusReader(memory as never, asked({}), null);
      await expect(reader.load(FIRST, signal)).rejects.toMatchObject({ status: 500 });
      return reader.lost(answer, signal, (error) => waits.push(error));
    };
    const reads = memory.count('read');
    expect(await lost()).toBe(false);
    expect(waits.map((e) => e.retryAfter)).toContain(60);
    expect(memory.count('read') - reads).toBeLessThanOrEqual(4 + IN_FLIGHT);
  });

  it('is not whole when a note is too long to tell what holds', async () => {
    const memory = new FakeMemory([
      {
        path: 'a.md',
        title: 'A',
        lines: [
          { text: 'retry budget', from: '2026-01-01' },
          { text: 'x', from: '2026-01-01', cites: ['Log'] },
        ],
      },
      { path: 'sources/log.md', title: 'Log', lines: [] },
    ]);
    const load = reading(memory, {}, '2026-03-01');
    expect((await load()).whole).toBe(true);
    memory.longest = 1;
    expect((await load()).whole).toBe(false);
  });

  it('stays refused for one match while another is read further', async () => {
    const memory = new FakeMemory([
      { path: 'a.md', title: 'A', lines: [{ text: 'retry budget' }], relations: [['uses', 'I']] },
      { path: 'b.md', title: 'B', lines: [{ text: 'retry budget' }] },
      { path: 'i.md', title: 'I', lines: [{ text: 'x', provenance: 'inferred' }] },
      ...Array.from({ length: 230 }, (_, i): FakeNote => ({
        path: `n/${i}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'B']],
      })),
    ]);
    const load = reading(memory, { prov: ['stated'] });
    expect((await load()).rest).not.toHaveProperty(memory.key('A'));
    const more = await load({ hits: HITS_STEP, more: { [memory.key('B')]: 210 } });
    expect(titles(more, 'context').length).toBeGreaterThan(200);
    expect(more.rest).not.toHaveProperty(memory.key('A'));
  });
});

describe('what a note is to the matches', () => {
  it('is weighed by the edges that hold, so shared evidence comes before the rest', async () => {
    // Twelve notes seem to cite all four matches, and on this day each cites one.
    const four = ['A', 'B', 'C', 'D'];
    const answer = await reading(
      new FakeMemory([
        ...four.map((title, i): FakeNote => ({
          path: `${title}.md`,
          title,
          lines: [{ text: 'retry budget', from: '2026-01-01', cites: i < 2 ? ['Shared'] : [] }],
        })),
        { path: 'sources/shared.md', title: 'Shared', lines: [] },
        ...Array.from({ length: 12 }, (_, i): FakeNote => {
          const now = four[i % 4] ?? '';
          return {
            path: `c/${String(i).padStart(2, '0')}.md`,
            title: `C${i}`,
            lines: [
              { text: 'x', from: '2026-01-01', cites: [now] },
              { text: 'x', from: '2026-06-01', cites: four.filter((t) => t !== now) },
            ],
          };
        }),
      ]),
      {},
      '2026-03-01',
    )();
    expect(titles(answer, 'source')).toEqual(['Shared']);
    expect(titles(answer, 'context')).toHaveLength(11);
  });

  it('does not let its evidence for one bring in a relation the filters hide', async () => {
    const answer = await reading(
      new FakeMemory([
        { path: 'a.md', title: 'A', lines: [{ text: 'retry budget', cites: ['B'] }] },
        {
          path: 'c.md',
          title: 'C',
          lines: [{ text: 'retry budget' }],
          relations: [['uses', 'B']],
        },
        { path: 'b.md', title: 'B', lines: [{ text: 'x', provenance: 'inferred' }] },
      ]),
      { prov: ['stated'] },
    )();
    expect(titles(answer, 'source')).toEqual(['B']);
    expect(answer.edges.map((e) => e.kind)).toEqual(['citation']);
  });

  it('is said of each match as it is', async () => {
    const memory = new FakeMemory([
      { path: 'a.md', title: 'A', lines: [{ text: 'retry budget', cites: ['B'] }] },
      { path: 'c.md', title: 'C', lines: [{ text: 'retry budget' }], relations: [['uses', 'B']] },
      { path: 'b.md', title: 'B', lines: [{ text: 'x' }] },
    ]);
    const answer = await reading(memory)();
    const b = answer.nodes.find((n) => n.title === 'B');
    if (!b) throw new Error('no B');
    expect(roleOf(b, connectionsOf(answer, b.key))).toBe('Source of A, connected to C');
  });

  it('is not named when it is left out, however long it is', async () => {
    const memory = new FakeMemory([
      {
        path: 'a.md',
        title: 'A',
        lines: [{ text: 'retry budget', from: '2026-01-01' }],
        relations: [['uses', 'Future restructuring']],
      },
      {
        path: 'f.md',
        title: 'Future restructuring',
        lines: [
          { text: 'x', from: '2026-06-01' },
          { text: 'x', from: '2026-06-01' },
        ],
      },
    ]);
    memory.longest = 1;
    const answer = await reading(memory, {}, '2026-03-01')();
    expect(answer.nodes.map((n) => n.title)).toEqual(['A']);
    expect(answer.notices.join()).toContain('Some connected notes are longer');
    expect(JSON.stringify(answer)).not.toMatch(/future|f\.md/i);
  });
});

describe('a call that fails', () => {
  it('leaves the matches shown, says whose connections are missing, and is asked again', async () => {
    const memory = new FakeMemory(threeHits());
    memory.before = (tool, args) => {
      if (tool === 'links' && args['note'] === 'decisions/gateway-limits.md')
        throw new ApiError(500, 'internal', 'broken');
    };
    const load = reading(memory);
    const answer = await load();
    expect(titles(answer, 'match')).toHaveLength(3);
    expect(answer.failed?.titles).toEqual(['Gateway limits']);
    memory.before = () => undefined;
    const again = await load();
    expect(again.failed).toBeNull();
    expect(again.edges).toHaveLength(3);
  });

  it('sends nothing more once the server asks for time', async () => {
    const memory = new FakeMemory(threeHits());
    memory.before = (tool) => {
      if (tool !== 'search')
        throw new ApiError(429, 'over_limit' as never, 'slow', undefined, undefined, 5);
    };
    const answer = await reading(memory)();
    expect(answer.failed?.error.retryAfter).toBe(5);
    // Those already on their way, and none after.
    expect(memory.calls.length).toBeLessThanOrEqual(1 + IN_FLIGHT);
  });

  it('is held to the longest wait of several', async () => {
    const memory = new FakeMemory(threeHits());
    let asked = 0;
    memory.before = async (tool) => {
      if (tool !== 'read') return;
      const [status, wait] = asked++ === 0 ? [429, 1] : [503, 60];
      await new Promise((resolve) => setTimeout(resolve, wait === 1 ? 0 : 5));
      throw new ApiError(status, 'refused', 'later', undefined, undefined, wait);
    };
    const answer = await reading(memory)();
    expect(answer.failed?.error.retryAfter).toBe(60);
  });

  it('is the whole answer when it is the search', async () => {
    const memory = new FakeMemory(threeHits());
    memory.before = () => {
      throw new ApiError(500, 'internal', 'broken');
    };
    await expect(reading(memory)()).rejects.toThrow('broken');
  });
});

it('says what the server left out, and when no note holds every word', async () => {
  const memory = new FakeMemory(threeHits());
  memory.extra = {
    match: 'partial',
    cut: true,
    partial: [{ vault: 'org' }, { vault: 'team/pay' }],
    unindexed: { notes: true },
  };
  const answer = await reading(memory)();
  expect(answer.partialMatch).toBe(true);
  expect(answer.notices).toHaveLength(3);
  expect(answer.notices).toContain('Only part of org, team/pay was searched.');
});
