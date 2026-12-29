import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Hit, LinksArgs } from '../api/generated';
import { MAX_CALLS, countOrigins, groupHits, readGrouped, traceHits, withGrouped } from './origins';
import { VAULT, ferry, idOf, madeMemory, type MadeLine } from './testing';

type Answer = (tool: string, args: unknown) => unknown;

function asking(answer: Answer) {
  const calls: Array<{ tool: string; args: unknown }> = [];
  const call = vi.fn((tool: string, args: unknown) => {
    calls.push({ tool, args });
    return new Promise((resolve) => {
      resolve(answer(tool, args));
    });
  });
  return { api: { call } as unknown as Parameters<typeof traceHits>[0], calls };
}

const live = () => new AbortController().signal;

async function grouped(answer: Answer, hits: Hit[]) {
  const { origins, error } = await traceHits(asking(answer).api, hits, live());
  const groups = groupHits(hits, (hit) => origins.get(hit) ?? null);
  return { origins, error, groups, members: groups.map((group) => group.hits) };
}

async function groupedOf(lines: MadeLine[], sources: string[], names = lines.map((l) => l.name)) {
  const memory = madeMemory(lines, sources);
  return grouped(memory.answer, names.map(memory.hit));
}

describe('hits by recorded origin', () => {
  it('puts ten copies together, and keeps the contrary source, with every rank', async () => {
    const { memory, hits } = ferry();
    const { groups, members } = await grouped(memory.answer, hits);
    expect(members).toEqual([[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [10], [11], [12], [13]]);
    expect(countOrigins(groups)).toBe(4);
    // The disagreement is told of the copies though it names only the third.
    expect(groups[0]?.ties).toEqual([
      expect.objectContaining({
        kind: 'contradicts',
        by: 'other',
        of: [2],
        hit: 10,
        other: { vault: VAULT, note: 'survey.md', line_id: idOf('survey') },
      }),
    ]);
    expect(groups[1]?.ties).toEqual([
      expect.objectContaining({ kind: 'contradicts', by: 'hit', of: [10], hit: 2 }),
    ]);
  });

  it('never puts two alike statements together that cite sources of their own', async () => {
    const { memory } = ferry();
    const hits = ['north-desk', 'south-desk'].map(memory.hit);
    expect(hits[0]?.text?.[0]?.replace('north', 'south')).toBe(hits[1]?.text?.[0]);
    // The two sources hold the same bytes, too: their checksums are equal.
    expect((await grouped(memory.answer, hits)).members).toEqual([[0], [1]]);
  });

  it('puts lines together that say different things and cite one source', async () => {
    const { members } = await groupedOf(
      [
        { name: 'a', text: 'The ferry leaves at nine', cites: ['minutes'] },
        { name: 'b', text: 'The crew is four', cites: ['minutes'] },
      ],
      ['minutes'],
    );
    expect(members).toEqual([[0, 1]]);
  });

  it('puts a source and the lines that cite it together, without a call for the source', async () => {
    const memory = madeMemory([{ name: 'a', text: 'Nine', cites: ['minutes'] }], ['minutes']);
    const hits = [
      memory.sourceHit('minutes', 3, 'It leaves at nine'),
      memory.hit('a'),
      memory.sourceHit('minutes', 9, 'Nine it is'),
    ];
    const { api, calls } = asking(memory.answer);
    const { origins } = await traceHits(api, hits, live());
    expect(groupHits(hits, (hit) => origins.get(hit) ?? null).map((g) => g.hits)).toEqual([
      [0, 1, 2],
    ]);
    expect(calls).toHaveLength(1);
  });

  it('keeps a line that cites a second source apart from those that cite only the first', async () => {
    const { members } = await groupedOf(
      [
        { name: 'a', text: 'One', cites: ['x'] },
        { name: 'b', text: 'Two', cites: ['x', 'y'] },
        { name: 'c', text: 'Three', cites: ['y', 'x'] },
      ],
      ['x', 'y'],
    );
    expect(members).toEqual([[0], [1, 2]]);
  });

  it('follows a line that cites another note to where that note leads', async () => {
    const { members, groups } = await groupedOf(
      [
        { name: 'digest', text: 'East quay', cites: ['minutes'] },
        { name: 'bulletin', text: 'The digest says east quay', cites: ['digest'] },
        { name: 'paper', text: 'The bulletin says so', cites: ['bulletin'] },
      ],
      ['minutes'],
    );
    expect(members).toEqual([[0, 1, 2]]);
    expect(groups[0]?.origin?.places).toEqual([
      expect.objectContaining({ note: 'sources/minutes.md' }),
    ]);
  });

  it('takes the code file a line is anchored to for an origin', async () => {
    const { members } = await groupedOf(
      [
        { name: 'a', text: 'Thirty days', anchor: 'src/refund.rs' },
        { name: 'b', text: 'A month', anchor: 'src/refund.rs' },
        { name: 'c', text: 'A month', anchor: 'src/other.rs' },
      ],
      [],
    );
    expect(members).toEqual([[0, 1], [2]]);
  });

  it('takes one code file cited from two vaults for one origin, and two sources for two', async () => {
    const memory = madeMemory(
      [
        { name: 'a', text: 'Thirty days', anchor: 'src/refund.rs' },
        { name: 'b', text: 'Thirty days', cites: ['minutes'] },
      ],
      ['minutes'],
    );
    const inOther = <T>(value: T) =>
      JSON.parse(JSON.stringify(value).replaceAll(`"${VAULT}"`, '"ops"')) as T;
    const hits = [memory.hit('a'), memory.hit('b')];
    const { members } = await grouped(
      (tool, args) => {
        const answer = memory.answer(tool, args);
        return (args as { vault: string }).vault === 'ops' ? inOther(answer) : answer;
      },
      [...hits, ...inOther(hits)],
    );
    expect(members).toEqual([[0, 2], [1], [3]]);
  });

  it('puts nothing with a line whose source cannot be opened, not even its twin', async () => {
    const { members, origins } = await groupedOf(
      [
        { name: 'a', text: 'Agreed', cites: ['closed-file'] },
        { name: 'b', text: 'Agreed', cites: ['closed-file'] },
        { name: 'c', text: 'Agreed', cites: ['minutes', 'closed-file'] },
        { name: 'd', text: 'Agreed', cites: ['minutes'] },
        { name: 'e', text: 'Said the first', cites: ['a'] },
      ],
      ['minutes'],
    );
    expect(members).toEqual([[0], [1], [2], [3], [4]]);
    const [a, , c, d, e] = [...origins.values()];
    expect(a).toMatchObject({ state: 'gap', gaps: ['unresolved'], places: [] });
    expect(c).toMatchObject({ state: 'gap', gaps: ['unresolved'] });
    expect(c?.places).toHaveLength(1);
    expect(d?.state).toBe('traced');
    // What is hidden behind another line leaves that line without an origin as well.
    expect(e).toMatchObject({ state: 'gap', gaps: ['unresolved'] });
  });

  it('tells a line that cites nothing from one whose records were not read', async () => {
    const memory = madeMemory(
      [
        { name: 'bare', text: 'Agreed' },
        { name: 'bare-too', text: 'Agreed' },
        { name: 'lost', text: 'Agreed', cites: ['minutes'] },
      ],
      ['minutes'],
    );
    const hits = ['bare', 'bare-too', 'lost'].map(memory.hit);
    const { origins, error, members } = await grouped((tool, args) => {
      if ((args as LinksArgs & { note: string }).note === 'lost.md') {
        throw new ApiError(404, 'not_found', 'gone');
      }
      return memory.answer(tool, args);
    }, hits);
    expect([...origins.values()].map(({ state }) => state)).toEqual(['none', 'none', 'failed']);
    // One line that is gone is no failure of the server.
    expect(error).toBeUndefined();
    expect(members).toEqual([[0], [1], [2]]);
  });

  it('does not take who agrees with a line, or cites it, for its origin', async () => {
    const { members, origins } = await groupedOf(
      [
        { name: 'a', text: 'East', cites: ['x'] },
        { name: 'b', text: 'Yes', cites: ['y'], endorses: ['a'], category: 'endorsed' },
        { name: 'c', text: 'Yes', endorses: ['a'], category: 'endorsed' },
        { name: 'd', text: 'East as well', cites: ['x'] },
      ],
      ['x', 'y'],
    );
    expect(members).toEqual([[0, 3], [1], [2]]);
    expect([...origins.values()][2]?.state).toBe('none');
  });
});

describe('disagreement and correction', () => {
  it('are never folded under what they speak against, though they cite the same source', async () => {
    const { members, groups } = await groupedOf(
      [
        { name: 'a', text: 'East', cites: ['x'] },
        { name: 'b', text: 'East', cites: ['x'] },
        { name: 'no', text: 'Not east', cites: ['x'], contradicts: ['b'] },
        { name: 'fix', text: 'West', cites: ['x'], replaces: ['a'] },
        { name: 'no-too', text: 'Not east', cites: ['x'], contradicts: ['b'] },
      ],
      ['x'],
    );
    // Two that say it of the same line, from the same source, are copies of each other.
    expect(members).toEqual([[0, 1], [2, 4], [3]]);
    expect(groups[0]?.ties.map(({ kind, by, of, hit }) => [kind, by, of, hit])).toEqual([
      ['supersedes', 'other', [0], 3],
      ['contradicts', 'other', [1], 2],
      ['contradicts', 'other', [1], 4],
    ]);
  });

  it('are told also when the search did not find them', async () => {
    const { memory } = ferry();
    const { groups } = await grouped(memory.answer, [memory.hit('copy-03')]);
    expect(groups[0]?.ties).toEqual([
      expect.objectContaining({
        hit: null,
        text: expect.stringContaining('The ferry cannot use the east quay') as string,
      }),
    ]);
  });

  it('are told also when the origin cannot be read, or the hit was cut', async () => {
    const memory = madeMemory(
      [
        { name: 'digest', text: 'East', cites: ['x'] },
        { name: 'a', text: 'The digest says east', cites: ['digest'] },
        { name: 'no', text: 'Not east', cites: ['y'], contradicts: ['a'] },
      ],
      ['x', 'y'],
    );
    const tie = expect.objectContaining({ kind: 'contradicts', by: 'other', hit: null }) as object;
    const lost = await grouped(
      (tool, args) => {
        if (tool === 'read') throw new ApiError(404, 'not_found', 'gone');
        return memory.answer(tool, args);
      },
      [memory.hit('a')],
    );
    expect(lost.groups[0]).toMatchObject({ origin: { state: 'failed', untold: false } });
    expect(lost.groups[0]?.ties).toEqual([tie]);

    const cut = await grouped(memory.answer, [{ ...memory.hit('a'), cut: true }]);
    expect(cut.groups[0]).toMatchObject({ origin: { state: 'gap', gaps: ['limit'] } });
    expect(cut.groups[0]?.ties).toEqual([tie]);
    // It may say more than the search gave of it.
    expect(cut.groups[0]?.origin?.untold).toBe(true);
  });

  it('are not called complete, nor their other line missing, when a page of them fails', async () => {
    const { memory } = ferry();
    memory.put({
      name: 'copy-03',
      text: 'East',
      cites: ['harbour-minutes'],
      contradicts: ['north-desk'],
      category: 'contradiction',
    });
    const pages = (fails: boolean) =>
      grouped(
        (tool, args) => {
          if ((args as { cursor?: string }).cursor === undefined) {
            const { edges } = memory.answer(tool, args) as { edges: Array<{ name?: string }> };
            const first = edges.filter(({ name }) => name === 'src');
            return { edges: first, more: true, cursor: 'c1' };
          }
          if (fails) throw new ApiError(500, 'internal', 'broken');
          return memory.answer(tool, { ...(args as object), cursor: undefined });
        },
        [memory.hit('copy-03')],
      );
    expect((await pages(true)).groups[0]).toMatchObject({
      origin: { state: 'failed', loose: [], untold: true },
      ties: [],
    });
    const read = await pages(false);
    expect(read.groups[0]).toMatchObject({ origin: { loose: [], untold: false } });
    expect(read.groups[0]?.ties).toHaveLength(2);
  });

  it('keep a line apart when the one it is about is not named or cannot be opened', async () => {
    const { members, origins } = await groupedOf(
      [
        { name: 'a', text: 'East', cites: ['x'] },
        { name: 'b', text: 'No', cites: ['x'], contradicts: ['hidden'], category: 'contradiction' },
        { name: 'c', text: 'No', cites: ['x'], category: 'contradiction' },
        { name: 'd', text: 'West', cites: ['x'], category: 'supersedes' },
      ],
      ['x'],
    );
    expect(members).toEqual([[0], [1], [2], [3]]);
    expect([...origins.values()].map(({ loose }) => loose)).toEqual([
      [],
      ['contradicts'],
      ['contradicts'],
      ['supersedes'],
    ]);
  });
});

describe('looking the origins up', () => {
  it('asks once for each line, and once for a note that several cite', async () => {
    const { memory, hits } = ferry();
    const first = asking(memory.answer);
    await traceHits(first.api, hits, live());
    expect(first.calls).toHaveLength(hits.length);
    const chain = madeMemory(
      [
        { name: 'digest', text: 'East', cites: ['x'] },
        ...['a', 'b', 'c'].map((name) => ({ name, text: 'So', cites: ['digest'] })),
      ],
      ['x'],
    );
    const second = asking(chain.answer);
    await traceHits(second.api, ['a', 'b', 'c'].map(chain.hit), live());
    expect(second.calls.filter(({ tool }) => tool === 'read')).toHaveLength(1);
    expect(second.calls.filter(({ tool }) => tool === 'links')).toHaveLength(4);
  });

  it('leaves a hit on its own when it takes too many calls, or an answer was cut', async () => {
    const steps = Array.from({ length: MAX_CALLS }, (_, i) => `step-${String(i)}`);
    const long = await groupedOf(
      steps.map((name, i) => ({ name, text: 'So', cites: [steps[i + 1] ?? 'x'] })),
      ['x'],
      ['step-0'],
    );
    expect([...long.origins.values()][0]).toMatchObject({ state: 'gap', gaps: ['limit'] });

    const { memory, hits } = ferry();
    const cut = await grouped(
      (tool, args) => ({ ...(memory.answer(tool, args) as object), cut: true }),
      hits.slice(0, 2),
    );
    expect(cut.members).toEqual([[0], [1]]);
  });

  it('reads every page of the links of a line', async () => {
    const { memory } = ferry();
    const { groups } = await grouped(
      (tool, args) => {
        const { edges } = memory.answer(tool, args) as { edges: unknown[] };
        const from = Number((args as { cursor?: string }).cursor ?? 0);
        return from + 1 < edges.length
          ? { edges: [edges[from]], more: true, cursor: String(from + 1) }
          : { edges: edges.slice(from), more: false };
      },
      [memory.hit('copy-03')],
    );
    expect(groups[0]?.origin?.state).toBe('traced');
    expect(groups[0]?.ties).toHaveLength(1);
  });

  it('asks no more once the server refuses, and says which hits it knows nothing of', async () => {
    const { memory, hits } = ferry();
    let answered = 0;
    const { api, calls } = asking((tool, args) => {
      if ((answered += 1) > 2) throw new ApiError(429, 'refused', 'Wait.', undefined, undefined, 5);
      return memory.answer(tool, args);
    });
    const { origins, error } = await traceHits(api, hits, live());
    expect(error?.status).toBe(429);
    expect(calls.length).toBeLessThan(7);
    const states = hits.map((hit) => origins.get(hit)?.state);
    expect(states.filter((state) => state === 'traced')).toHaveLength(2);
    expect(states.filter((state) => state === 'failed')).toHaveLength(hits.length - 2);
    expect(groupHits(hits, (hit) => origins.get(hit) ?? null)).toHaveLength(hits.length - 1);
  });

  it('goes no further on hits it had begun once the server refuses', async () => {
    const memory = madeMemory(
      [
        { name: 'digest', text: 'East', cites: ['x'] },
        { name: 'brief', text: 'East', cites: ['x'] },
        { name: 'a', text: 'So', cites: ['x'] },
        { name: 'b', text: 'So', cites: ['digest'] },
        { name: 'c', text: 'So', cites: ['brief'] },
      ],
      ['x'],
    );
    const calls: string[] = [];
    let refused: () => void = () => undefined;
    const after = new Promise<void>((resolve) => {
      refused = resolve;
    });
    const call = async (tool: string, args: { note: string }) => {
      calls.push(`${tool} ${args.note}`);
      if (args.note === 'a.md') throw new ApiError(429, 'refused', 'Wait.');
      await after;
      return memory.answer(tool, args);
    };
    const traced = traceHits(
      { call } as unknown as Parameters<typeof traceHits>[0],
      ['a', 'b', 'c'].map(memory.hit),
      live(),
    );
    await new Promise((resolve) => setTimeout(resolve));
    refused();
    const { origins, error } = await traced;
    expect(calls).toEqual(['links a.md', 'links b.md', 'links c.md']);
    expect([...origins.values()].map(({ state }) => state)).toEqual(['failed', 'failed', 'failed']);
    expect(error?.status).toBe(429);
  });

  it('tells of the refusal that asks for the longest wait, of those that came together', async () => {
    const { memory, hits } = ferry();
    const { api } = asking((tool, args) => {
      const { note } = args as { note: string };
      if (note === 'copy-01.md') throw new ApiError(500, 'internal', 'broken');
      if (note === 'copy-02.md') {
        throw new ApiError(429, 'refused', 'Wait.', undefined, undefined, 60);
      }
      if (note === 'copy-03.md') throw new ApiError(503, 'internal', 'Wait.');
      return memory.answer(tool, args);
    });
    expect((await traceHits(api, hits, live())).error?.retryAfter).toBe(60);
  });

  it('tells of the refusal, not of a line that was gone before it', async () => {
    const { memory, hits } = ferry();
    const { api } = asking((tool, args) => {
      const { note } = args as { note: string };
      if (note === 'copy-01.md') throw new ApiError(404, 'not_found', 'gone');
      if (note === 'copy-05.md') throw new ApiError(429, 'refused', 'Wait.');
      return memory.answer(tool, args);
    });
    expect((await traceHits(api, hits, live())).error?.status).toBe(429);
  });

  it('has nothing to look up for code, history and whole notes', async () => {
    const { api, calls } = asking(() => {
      throw new Error('asked');
    });
    const hits: Hit[] = [
      { loc: { repo: 'payments', path: 'a.rs', commit: 'c' }, scope: 'code', score: 1 },
      { loc: { repo: 'payments', commit: 'c' }, scope: 'commits', score: 1 },
      { loc: { vault: VAULT, note: 'a.md', checksum: 'sha256:0' }, scope: 'notes', score: 1 },
    ];
    const { origins } = await traceHits(api, hits, live());
    expect(calls).toEqual([]);
    expect(hits.map((hit) => origins.get(hit)?.state)).toEqual(['apart', 'apart', 'apart']);
  });
});

it('keeps the grouped view in the address, and leaves any other address as it is', () => {
  expect(withGrouped('q=ferry', false)).toBe('q=ferry');
  const address = withGrouped('q=ferry', true);
  expect(address).toBe('q=ferry&group=origin');
  expect(readGrouped(new URLSearchParams(address))).toBe(true);
  expect(readGrouped(new URLSearchParams('q=ferry&group=note'))).toBe(false);
});
