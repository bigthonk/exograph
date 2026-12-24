import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import { EMPTY_STATE, type SearchState } from '../../search/grammar';
import { CONTEXT_CAP, FocusReader, HITS_STEP, IN_FLIGHT, OWN_CAP, type Wanted } from './reader';
import { FakeMemory, anchorOf, threeHits, type FakeNote } from './testing';
import { connectionsOf, countLine } from './words';

const FIRST: Wanted = { hits: HITS_STEP, more: {} };
const asked = (over: Partial<SearchState> = {}): SearchState => ({
  ...EMPTY_STATE,
  scope: ['notes'],
  q: 'retry budget',
  ...over,
});

function reading(memory: FakeMemory, over: Partial<SearchState> = {}, day: string | null = null) {
  const reader = new FocusReader(
    memory as never,
    asked({ ...over, ...(day ? { as_of: day } : {}) }),
    day,
  );
  return (wanted = FIRST) => reader.load(wanted, new AbortController().signal);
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
    expect(answer.rest[key]).toEqual({ count: 20 - OWN_CAP, exact: true });
    const before = memory.count('read');
    const more = await load({ hits: HITS_STEP, more: { [key]: 6 } });
    expect(titles(more, 'context')).toHaveLength(OWN_CAP + 6);
    expect(more.rest[key]?.count).toBe(20 - OWN_CAP - 6);
    // Only what is new is read, and what was shown keeps its place.
    expect(memory.count('read') - before).toBe(6);
    expect(memory.count('links')).toBe(1);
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
    expect(answer.failed?.titles).toEqual(['gateway-limits']);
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
    partial: [{ vault: 'org' }],
    unindexed: { notes: true },
  };
  const answer = await reading(memory)();
  expect(answer.partialMatch).toBe(true);
  expect(answer.notices).toHaveLength(3);
});
