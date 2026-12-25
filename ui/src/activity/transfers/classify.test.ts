import { describe, expect, it } from 'vitest';

import { classifyTransfers, explainGap, explainTransfer, LIMITS } from '.';
import {
  author,
  FIRST_AGENT,
  HANDOFF,
  IDS,
  LAUNCH,
  LOG,
  SECOND_AGENT,
  story,
  VAULT,
  type StoryLine,
  type StoryRead,
} from './fixture';
import type { GapReason, Transfer, TransferInput, TransferOptions } from './types';

const A = 'aaaaaaaaaaaa';
const A2 = 'aaaaaaaaaaab';
const B = 'bbbbbbbbbbbb';
const B2 = 'bbbbbbbbbbbc';

/** A line of the first agent, and one of the second that cites it an hour later. */
const source: StoryLine = { id: A, by: FIRST_AGENT, text: 'Use tabs', t: '2026-12-01T09:00:00Z' };
const cites: StoryLine = {
  id: B,
  by: SECOND_AGENT,
  note: LOG,
  text: `Did so, see [[Launch#^${A}]]`,
  t: '2026-12-01T10:00:00Z',
  points: [{ name: 'mentions', to: A }],
};
const readBy = (t: string, more: Partial<StoryRead> = {}): StoryRead => ({
  by: SECOND_AGENT.actor,
  t,
  ...more,
});

function run(lines: StoryLine[], calls: StoryRead[] = [], options?: TransferOptions) {
  return classifyTransfers(story(lines, calls), options);
}
const brief = (transfers: Transfer[]) =>
  transfers.map((t) => [
    t.kind,
    t.source.line_id,
    t.receiver.actor,
    t.destination?.line_id,
    t.strength,
  ]);
const reasons = (result: { gaps: { reason: GapReason }[] }) =>
  result.gaps.map((gap) => gap.reason).sort();

describe('a handoff between two agents', () => {
  const result = classifyTransfers(HANDOFF);

  it('tells reads, a citation and an action apart', () => {
    const to = SECOND_AGENT.actor;
    expect(brief(result.transfers)).toEqual([
      ['read', IDS.thursday, to, undefined, 'sent'],
      ['read', IDS.rehearse, to, undefined, 'sent'],
      ['read', IDS.friday, to, undefined, 'sent'],
      ['citation', IDS.rehearse, to, IDS.rehearsed, 'named-after-line'],
      ['action', IDS.friday, to, IDS.endorsed, 'named-after-line'],
    ]);
  });

  it('gives author, receiver, time, both places and what it rests on', () => {
    const action = result.transfers.at(-1);
    expect(action).toMatchObject({
      action: 'endorses',
      source: { vault: VAULT, note: LAUNCH, line_id: IDS.friday, author: FIRST_AGENT },
      receiver: { actor: 'agent:second-assistant', chain: SECOND_AGENT.chain },
      destination: { vault: VAULT, note: LOG, line_id: IDS.endorsed },
      time: { at: '2026-12-03T10:06:00Z', basis: 'write-log' },
      repeats: 0,
    });
    expect(action?.support.map((s) => s.kind)).toEqual(['link', 'read', 'read-set']);
    expect(result.transfers[0]?.time).toEqual({ at: '2026-12-03T10:00:00.000Z', basis: 'trace' });
  });

  it('does not count the later write that names nothing, and says so', () => {
    expect(result.gaps).toEqual([
      {
        reason: 'write-names-nothing',
        count: 1,
        examples: [{ vault: VAULT, note: LOG, line_id: IDS.unrelated }],
      },
    ]);
  });

  it('marks the source that had been replaced when it was read', () => {
    expect(result.transfers.map((t) => t.source.replaced)).toEqual([
      'before',
      'none',
      'none',
      'none',
      'none',
    ]);
  });

  it('explains each in a sentence', () => {
    expect(result.transfers.map(explainTransfer)).toEqual([
      'second-assistant was sent a line by first-assistant at 2026-12-03T10:00:00.000Z. Nothing records whether it was used. The line had already been replaced by then.',
      'second-assistant was sent a line by first-assistant at 2026-12-03T10:00:00.000Z. Nothing records whether it was used.',
      'second-assistant was sent a line by first-assistant at 2026-12-03T10:00:00.000Z. Nothing records whether it was used.',
      'second-assistant cited a line by first-assistant at 2026-12-03T10:05:00Z. This agent had been sent the line before.',
      'second-assistant endorsed a line by first-assistant at 2026-12-03T10:06:00Z. This agent had been sent the line before.',
    ]);
    expect(result.gaps.map(explainGap)).toEqual([
      "Lines written after a note that has another agent's lines was sent, which name no such line: not counted as use: 1.",
    ]);
    expect(LIMITS).toHaveLength(3);
  });

  it('gives the same answer whatever the order of the input', () => {
    const turned: TransferInput = {
      ...HANDOFF,
      writes: [...(HANDOFF.writes ?? [])].reverse(),
      reads: [...(HANDOFF.reads ?? [])].reverse(),
      links: [...(HANDOFF.links ?? [])].reverse(),
    };
    expect(classifyTransfers(turned).transfers).toEqual(result.transfers);
  });
});

describe('strength', () => {
  it('is weakest for a citation with no delivery on record', () => {
    const { transfers } = run([source, cites]);
    expect(brief(transfers)).toEqual([['citation', A, SECOND_AGENT.actor, B, 'named']]);
  });

  it('takes the write log as serving the note, not the line', () => {
    const { transfers } = run([source, { ...cites, served: [LAUNCH] }]);
    expect(transfers[0]?.strength).toBe('named-after-note');
  });

  it('does not take a read after the write as its reason', () => {
    const { transfers } = run([source, cites], [readBy('2026-12-01T11:00:00.000Z')]);
    expect(brief(transfers).map(([kind, , , , strength]) => [kind, strength])).toEqual([
      ['citation', 'named'],
      ['read', 'sent'],
    ]);
  });

  it('does not take a read by somebody else as its reason', () => {
    const third = author('agent:third');
    const { transfers } = run(
      [source, cites],
      [readBy('2026-12-01T09:30:00.000Z', { by: third.actor })],
    );
    expect(transfers.at(-1)?.strength).toBe('named');
  });

  it('orders a read and a write of one second by the trace', () => {
    const input = story([source, cites], [readBy('2026-12-01T10:00:00.100Z')]);
    const write = {
      seq: 2,
      t: '2026-12-01T10:00:00.400Z',
      session: 's-agent:second-assistant',
      tool: 'note_append',
      ok: true,
      ms: 40,
      write: { vault: VAULT, note: LOG, line_ids: [B] },
    };
    expect(classifyTransfers(input).transfers.at(-1)?.strength).toBe('named');
    const calls = [...(input.calls ?? []), write];
    const strengths = classifyTransfers({ ...input, calls }).transfers.map((t) => t.strength);
    expect(strengths).toContain('named-after-line');
    // The same line sent again by another session did not make it.
    const again = calls.map((c) => (c === write ? { ...write, session: 'other' } : c));
    expect(classifyTransfers({ ...input, calls: again }).transfers.map((t) => t.strength)).toEqual(
      expect.not.arrayContaining(['named-after-line']),
    );
  });
});

describe('what a recorded read shows', () => {
  const later: StoryLine = { ...source, id: A2, text: 'Use spaces', category: 'supersedes' };
  const replacing: StoryLine = {
    ...later,
    t: '2026-12-01T09:10:00Z',
    points: [{ name: 'supersedes', to: A }],
  };
  const at = '2026-12-01T10:00:00.000Z';
  const sent = (calls: StoryRead[]) =>
    run([source, replacing], calls).transfers.map((t) => t.source.line_id);

  it('holds every line when it sent as many lines as the note has', () => {
    const { transfers } = run([source, replacing], [readBy(at)]);
    expect(transfers.map((t) => t.source.line_id)).toEqual([A, A2]);
    expect(transfers[0]?.support).toEqual([
      { kind: 'read', t: at, session: 's-agent:second-assistant', seq: 1, shown: 'counted' },
    ]);
  });

  it('holds the lines a detailed read names', () => {
    const { transfers, gaps } = run([source, replacing], [readBy(at, { lines: 1, names: [A] })]);
    expect(transfers.map((t) => t.source.line_id)).toEqual([A]);
    expect(transfers[0]?.support[0]).toMatchObject({ shown: 'named' });
    expect(gaps).toEqual([]);
  });

  it('does not hold a replacement that is only listed by its id', () => {
    // As the server records a concise read of the first line: the replacement's id alone.
    const result = run([source, replacing], [readBy(at, { lines: 1, names: [A2] })]);
    expect(result.transfers).toEqual([]);
    expect(result.gaps).toEqual([
      {
        reason: 'read-lines-unknown',
        count: 2,
        examples: [
          { vault: VAULT, note: LAUNCH, line_id: A },
          { vault: VAULT, note: LAUNCH, line_id: A2 },
        ],
      },
    ]);
  });

  it('leaves a span open, with no line taken from it', () => {
    const result = run([source, replacing], [readBy(at, { lines: 3 })]);
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['read-lines-unknown']);
  });

  it('proves lines by count exactly where every span of that size holds them', () => {
    // Twelve lines of text, the observations at 5 to 12. Every size and every span is tried.
    const eight = Array.from({ length: 8 }, (_, i): StoryLine => ({
      ...source,
      id: `${A.slice(1)}${i}`,
      text: `Line ${i}`,
    }));
    for (let n = 1; n <= 12; n += 1) {
      const spans = Array.from({ length: 12 - n + 1 }, (_, i) => [i + 1, i + n] as const);
      const always = eight.filter((_, i) =>
        spans.every(([from, to]) => from <= i + 5 && i + 5 <= to),
      );
      const { transfers } = run(eight, [readBy(at, { lines: n })]);
      expect(transfers.map((t) => t.source.line_id)).toEqual(always.map((line) => line.id));
    }
  });

  it('is not proved against a detailed read that left the line out', () => {
    // By its count the read held the whole note as it is now. But it names what it sent, and
    // the last two lines are not there: lines were taken out since.
    const third: StoryLine = { ...source, id: B2, text: 'Use neither' };
    const result = run([source, replacing, third], [readBy(at, { lines: 7, names: [A] })]);
    expect(result.transfers.map((t) => t.source.line_id)).toEqual([A]);
    expect(result.gaps).toEqual([]);
  });

  it('is not proved by a read of more lines than the note has now', () => {
    // Read before two lines above were taken out by hand: six lines sent, five left.
    const result = run([source], [readBy(at, { lines: 6 })]);
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['read-lines-unknown']);
  });

  it('is judged alike whether or not a call names places the viewer may not read', () => {
    const many = Array.from({ length: 49 }, (_, i): StoryLine => ({
      ...source,
      id: `${A.slice(2)}${10 + i}`,
      text: `Line ${i}`,
    }));
    const names = many.map((line) => line.id);
    const input = story([...many, source], [readBy(at, { names, lines: 49 })]);
    const calls = (input.calls ?? []).map((call) => ({
      ...call,
      touched: [
        ...(call.touched ?? []),
        { kind: 'note' as const, vault: 'team/secret', note: 'n.md', line_id: A2 },
      ],
    }));
    expect(classifyTransfers({ ...input, calls })).toEqual(classifyTransfers(input));
  });

  it('is no longer open once a later read shows the line', () => {
    const result = run(
      [source, replacing],
      [readBy(at, { lines: 3 }), readBy('2026-12-01T10:01:00.000Z')],
    );
    expect(result.transfers).toHaveLength(2);
    expect(result.gaps).toEqual([]);
  });

  it.each<[string, Partial<StoryRead>]>([
    ['a refused read', { over: { ok: false } }],
    ['a search hit', { names: [A], over: { tool: 'search' } }],
    ['links', { names: [A], over: { tool: 'links' } }],
    [
      'code that the line is anchored to',
      { names: [A], over: { subject: { kind: 'code', repo: 'example.test/a', path: 'a.rs' } } },
    ],
    ['a person', { names: [A], over: { chain: ['person:alice'] } }],
    ['a caller that is not shown', { names: [A], over: { chain: [] } }],
  ])('is not %s', (_, more) => {
    expect(sent([readBy(at, more)])).toEqual([]);
  });

  it('is not known for a note read in two versions, or for a line written about then', () => {
    const input = story([source], [readBy(at)]);
    const [read] = input.reads ?? [];
    if (!read || !('note' in read.loc)) throw new Error('no read');
    const other = { ...read, loc: { ...read.loc, checksum: 'sha256:other' } };
    // Nor for one of which only a span was read: where it ends is not where the note does.
    const span = { ...read, loc: { ...read.loc, lines: [1, 5] as [number, number] } };
    expect(reasons(classifyTransfers({ ...input, reads: [span] }))).toEqual(['read-lines-unknown']);
    const mixed = classifyTransfers({ ...input, reads: [read, other] });
    expect(mixed.transfers).toEqual([]);
    expect(reasons(mixed)).toEqual(['read-lines-unknown']);

    const stampOnly = run(
      [{ id: A, by: FIRST_AGENT, text: 'x', stamp: '2026-12-01' }],
      [readBy(at)],
    );
    expect(stampOnly.transfers).toEqual([]);
    expect(reasons(stampOnly)).toEqual(['time-unclear']);
  });

  it('may hold lines past the fifty places a call keeps', () => {
    const many = Array.from({ length: 52 }, (_, i): StoryLine => {
      const id = i.toString(16).padStart(12, '0');
      return { id, by: FIRST_AGENT, text: `Line ${i}`, t: '2026-12-01T09:00:00Z' };
    });
    const names = many.slice(0, 50).map((line) => line.id);
    const result = run([...many, source], [readBy(at, { names, lines: 55 })]);
    expect(result.transfers).toHaveLength(51); // one more by count
    expect(result.gaps).toMatchObject([{ reason: 'read-lines-unknown', count: 2 }]);
  });
});

describe('counted once', () => {
  it('repeated reads, in any session and from any client', () => {
    const calls = [
      readBy('2026-12-01T10:00:00.000Z'),
      readBy('2026-12-01T10:00:01.000Z'),
      readBy('2026-12-01T12:00:00.000Z', { session: 'later', over: { client: 'other 2.0' } }),
    ];
    const { transfers } = run([source], calls);
    expect(transfers).toHaveLength(1);
    expect(transfers[0]).toMatchObject({ repeats: 2, time: { at: '2026-12-01T10:00:00.000Z' } });
    expect(explainTransfer(transfers[0] as Transfer)).toContain('Recorded 2 times more');
  });

  it('a call that both a page and the live stream hold', () => {
    const input = story([source], [readBy('2026-12-01T10:00:00.000Z')]);
    const calls = [...(input.calls ?? []), ...(input.calls ?? [])];
    expect(classifyTransfers({ ...input, calls }).transfers[0]?.repeats).toBe(0);
  });

  it('a citation written again after a change of model and client, on another day', () => {
    const newer = author(SECOND_AGENT.actor, { model: 'example/newer', harness: 'other 2.0' });
    const again: StoryLine = { ...cites, id: B2, by: newer, t: '2026-12-02T10:00:00Z' };
    const { transfers } = run([source, again, cites]);
    expect(transfers).toHaveLength(1);
    expect(transfers[0]).toMatchObject({ destination: { line_id: B }, repeats: 1 });
  });

  it('a source its author wrote twice, read in one call or in two', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const twice: StoryLine = { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' };
    const once = run([source, twice], [readBy('2026-12-01T10:00:00.000Z')]).transfers;
    expect(once).toMatchObject([{ source: { line_id: A }, repeats: 0 }]);
    const calls = [readBy('2026-12-01T10:00:00.000Z'), readBy('2026-12-01T11:00:00.000Z')];
    expect(run([source, twice], calls).transfers).toMatchObject([{ repeats: 1 }]);
    // The same words by another agent are that agent's own.
    const third = { ...twice, by: author('agent:third') };
    expect(run([source, third], calls).transfers).toHaveLength(2);
  });

  it('a citation written again after its source was written again', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const twice: StoryLine = { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' };
    const again: StoryLine = {
      ...cites,
      id: B2,
      text: `Did so, see [[Launch#^${A2}]]`,
      t: '2026-12-01T11:00:00Z',
      points: [{ name: 'mentions', to: A2 }],
    };
    expect(run([source, twice, cites, again]).transfers).toMatchObject([
      { source: { line_id: A }, destination: { line_id: B }, repeats: 1 },
    ]);
    // The same words about another line are another citation.
    const different = { ...twice, text: 'Use spaces' };
    expect(run([source, different, cites, again]).transfers).toHaveLength(2);
  });

  it('a retried citation, also when another note has a line with the same id', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const twice: StoryLine = { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' };
    const copy: StoryLine = { ...twice, note: LOG };
    const cite = (id: string, to: string, t: string): StoryLine => ({
      ...cites,
      id,
      t,
      text: `Did so, see [[Launch#^${to}]]`,
      points: [{ name: 'mentions', to: { note: LAUNCH, line_id: to } }],
    });
    const lines = [cite(B, A, '2026-12-01T10:00:00Z'), cite(B2, A2, '2026-12-01T11:00:00Z')];
    for (const order of [
      [source, twice, copy, ...lines],
      [copy, source, twice, ...lines],
    ]) {
      expect(run(order).transfers).toMatchObject([
        { source: { note: LAUNCH, line_id: A }, repeats: 1 },
      ]);
    }
  });

  it('lines of one second that say the same, by the higher in the note', () => {
    const again: StoryLine = { ...source, by: author(FIRST_AGENT.actor, { model: 'example/2' }) };
    const cited = run([{ ...source, id: A2 }, again, cites]);
    expect(cited.transfers).toMatchObject([{ source: { line_id: A, countAs: { line_id: A2 } } }]);
  });

  it('lines of a note that was not read, by the earlier one', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const later: StoryLine = { ...source, by: newer, t: '2026-12-01T09:30:00Z' };
    const input = story([later, { ...source, id: A2 }, cites]);
    expect(classifyTransfers({ ...input, reads: [] }).transfers).toMatchObject([
      { source: { line_id: A, countAs: { line_id: A2 } } },
    ]);
  });

  it('counts by a line that was there at the cutoff', () => {
    // The day of the stamp began, somewhere, before the first writing.
    const again: StoryLine = { ...source, id: A2, stamp: '2026-12-01' };
    delete again.t;
    const asOf = '2026-12-01T10:30:00Z';
    for (const lines of [
      [source, again, cites],
      [again, source, cites],
    ]) {
      expect(run(lines, [], { asOf }).transfers).toMatchObject([
        { source: { line_id: A, countAs: { line_id: A } } },
      ]);
    }
  });

  it('two pointers with one id in two notes, after a retry', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const twice: StoryLine = { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' };
    const both = (id: string, to: string, t: string): StoryLine => ({
      ...cites,
      id,
      t,
      note: 'work/third.md',
      text: `Applied [[Launch#^${to}]] and [[Log#^${A2}]]`,
      points: [
        { name: 'mentions', to: { note: LAUNCH, line_id: to } },
        { name: 'mentions', to: { note: LOG, line_id: A2 } },
      ],
    });
    const { transfers } = run([
      source,
      twice,
      { ...twice, note: LOG },
      both(B, A, '2026-12-01T10:00:00Z'),
      both(B2, A2, '2026-12-01T11:00:00Z'),
    ]);
    expect(transfers.map((t) => [t.source.countAs, t.repeats])).toEqual([
      [{ vault: VAULT, note: LAUNCH, line_id: A }, 1],
      [{ vault: VAULT, note: LOG, line_id: A2 }, 1],
    ]);
  });

  it('a source written again after the line it points at was written again', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const [C, C2] = ['cccccccccccc', 'cccccccccccd'];
    const ground = (id: string, t: string): StoryLine => ({ ...source, id, t, text: 'Tabs align' });
    const based = (id: string, on: string, t: string): StoryLine => ({
      ...source,
      id,
      t,
      by: newer,
      text: `Use tabs, as [[Launch#^${on}]] says`,
      points: [{ name: 'mentions', to: on }],
    });
    const { transfers } = run([
      ground(C, '2026-12-01T09:00:00Z'),
      based(A, C, '2026-12-01T09:01:00Z'),
      ground(C2, '2026-12-01T09:02:00Z'),
      based(A2, C2, '2026-12-01T09:03:00Z'),
      cites,
      { ...cites, id: B2, points: [{ name: 'mentions', to: A2 }], text: `See [[Launch#^${A2}]]` },
    ]);
    expect(transfers.map(({ source: { countAs } }) => countAs.line_id)).toEqual([A, A]);
  });

  it('a line read and cited under two ids, counted as one', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    // The one higher in the note stands for both, though its id is the greater.
    const first: StoryLine = { ...source, id: A2 };
    const again: StoryLine = { ...source, by: newer, t: '2026-12-01T09:30:00Z' };
    const read = readBy('2026-12-01T09:45:00.000Z');
    const { transfers } = run([first, again, cites], [read]);
    expect(transfers.map(({ kind, source: { countAs } }) => [kind, countAs.line_id])).toEqual([
      ['read', A2],
      ['citation', A2],
    ]);
    expect(transfers[1]?.source.line_id).toBe(A); // the evidence names this one
  });

  describe('one line that cites a source and its second writing', () => {
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const copy: StoryLine = { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' };
    const onlyCopy = readBy('2026-12-01T09:45:00.000Z', { names: [A2], lines: 1 });
    const both = (names: string[], more: Partial<StoryLine> = {}): StoryLine => ({
      ...cites,
      text: `Did so, see [[Launch#^${A}]] and [[Launch#^${A2}]]`,
      points: names.map((to) => ({ name: 'mentions', to })),
      ...more,
    });

    it.each([[[A, A2]], [[A2, A]]])('counts once, by its best evidence: %j', (order) => {
      const { transfers } = run([source, copy, both(order)], [onlyCopy]);
      expect(transfers.filter((t) => t.kind === 'citation')).toMatchObject([
        {
          source: { line_id: A2, countAs: { line_id: A } },
          strength: 'named-after-line',
          support: [{ kind: 'link' }, { kind: 'read', shown: 'named' }],
          repeats: 0,
        },
      ]);
    });

    it('names the same writing in any order of the links when the evidence is equal', () => {
      const [one, other] = [run([source, copy, both([A, A2])]), run([source, copy, both([A2, A])])];
      expect(one.transfers).toMatchObject([{ source: { line_id: A }, strength: 'named' }]);
      expect(other).toEqual(one);
    });

    it('counts a second such line as one more', () => {
      const again = both([A2, A], { id: B2, t: '2026-12-01T11:00:00Z' });
      for (const lines of [
        [both([A, A2]), again],
        [again, both([A2, A])],
      ]) {
        const { transfers } = run([source, copy, ...lines]);
        expect(transfers).toMatchObject([{ destination: { line_id: B }, repeats: 1 }]);
      }
    });

    it('is the action alone when it acts on one and mentions the other', () => {
      for (const [acts, mentions] of [
        [A, A2],
        [A2, A],
      ] as const) {
        const line = both([], {
          points: [
            { name: 'mentions', to: mentions },
            { name: 'endorses', to: acts },
          ],
        });
        expect(run([source, copy, line]).transfers).toMatchObject([
          { kind: 'action', action: 'endorses', source: { line_id: acts }, repeats: 0 },
        ]);
      }
    });
  });

  it('a citation of two sources, after both were written again', () => {
    const C = 'cccccccccccc';
    const C2 = 'cccccccccccd';
    const newer = author(FIRST_AGENT.actor, { model: 'example/newer' });
    const other: StoryLine = { ...source, id: C, text: 'Use two' };
    const both = (id: string, t: string, one: string, two: string): StoryLine => ({
      ...cites,
      id,
      t,
      text: `Applied [[Launch#^${one}]] and [[Launch#^${two}]]`,
      points: [
        { name: 'mentions', to: one },
        { name: 'mentions', to: two },
      ],
    });
    const { transfers } = run([
      source,
      other,
      { ...source, id: A2, by: newer, t: '2026-12-01T09:30:00Z' },
      { ...other, id: C2, by: newer, t: '2026-12-01T09:30:00Z' },
      both(B, '2026-12-01T10:00:00Z', A, C),
      both(B2, '2026-12-01T11:00:00Z', A2, C2),
    ]);
    expect(transfers.map((t) => [t.source.line_id, t.repeats])).toEqual([
      [A, 1],
      [C, 1],
    ]);
  });

  it('a line that both mentions and replaces another, as the action', () => {
    const both: StoryLine = {
      ...cites,
      points: [
        { name: 'contradicts', to: A },
        { name: 'mentions', to: A },
      ],
    };
    const { transfers } = run([source, both]);
    expect(transfers.map((t) => [t.kind, t.action])).toEqual([['action', 'contradicts']]);
  });

  it('but not two different lines about one source', () => {
    const other: StoryLine = { ...cites, id: B2, text: `Again, [[Launch#^${A}]]` };
    expect(run([source, cites, other]).transfers).toHaveLength(2);
  });
});

describe('one agent under several names', () => {
  it('does not hand over to itself when its model or its principal changes', () => {
    const newer = author(FIRST_AGENT.actor, {
      model: 'example/newer',
      chain: [FIRST_AGENT.actor],
    });
    const result = run(
      [source, { ...cites, by: newer }],
      [readBy('2026-12-01T09:30:00.000Z', { by: FIRST_AGENT.actor })],
    );
    expect(result).toEqual({ transfers: [], gaps: [] });
  });

  it('does not hand over to an alias the caller names, also through a circle', () => {
    const lines = [source, cites];
    const calls = [readBy('2026-12-01T09:30:00.000Z')];
    const [first, second] = [FIRST_AGENT.actor, SECOND_AGENT.actor];
    expect(run(lines, calls).transfers).toHaveLength(2);
    expect(run(lines, calls, { aliases: { [second]: first } }).transfers).toEqual([]);
    expect(run(lines, calls, { aliases: { [second]: first, [first]: second } }).transfers).toEqual(
      [],
    );
  });

  it('counts two aliases of the receiver as one', () => {
    const calls = [
      readBy('2026-12-01T10:00:00.000Z'),
      readBy('2026-12-01T11:00:00.000Z', { by: 'agent:second-old' }),
    ];
    const { transfers } = run([source], calls, {
      aliases: { 'agent:second-old': SECOND_AGENT.actor },
    });
    expect(transfers).toMatchObject([{ receiver: { actor: SECOND_AGENT.actor }, repeats: 1 }]);
  });

  it('hands over between two agents of one person', () => {
    expect(run([source, cites]).transfers).toHaveLength(1);
  });
});

describe('who counts as an agent', () => {
  it('leaves people out on both sides', () => {
    const alice = author('person:alice');
    expect(run([{ ...source, by: alice }, cites]).transfers).toEqual([]);
    expect(run([source, { ...cites, by: alice }]).transfers).toEqual([]);
  });

  it('knows a person configured as an agent by the record of a line', () => {
    const person = author('agent:reviewer', { kind: 'human' });
    const own: StoryLine = { ...cites, by: person, points: [], text: 'Mine' };
    const read = readBy('2026-12-01T10:30:00.000Z', { by: person.actor });
    expect(run([source, own], [read]).transfers).toEqual([]);
    // Also when the read was made under an older name of theirs.
    const old = readBy('2026-12-01T10:30:00.000Z', { by: 'agent:old' });
    const aliases = { 'agent:old': person.actor };
    expect(run([source, own], [old], { aliases }).transfers).toEqual([]);
    // A line from after the cutoff does not count: the answer for a day stays the same.
    const asOf = '2026-12-01T10:45:00Z';
    const late: StoryLine = { ...own, t: '2026-12-01T11:00:00Z' };
    expect(run([source, late], [read], { asOf }).transfers).toEqual(
      run([source], [read], { asOf }).transfers,
    );
    // Without one the trace does not tell, so no kind is given.
    const [transfer] = run([source], [read]).transfers;
    expect(transfer?.receiver).toEqual({ actor: person.actor, chain: person.chain });
    expect(run([source, cites], [readBy('2026-12-01T09:30:00.000Z')]).transfers).toMatchObject([
      { receiver: { kind: 'ai' } },
      { receiver: { kind: 'ai' } },
    ]);
  });

  it('leaves a person out under every name, as receiver and as source', () => {
    const person = author('agent:reviewer', { kind: 'human' });
    const old = author('agent:reviewer-old');
    const own: StoryLine = { ...cites, id: B2, by: person, points: [], text: 'Mine' };
    const aliases = { 'agent:reviewer-old': 'agent:reviewer' };
    expect(run([source, { ...cites, by: old }, own]).transfers).toHaveLength(1);
    expect(run([source, { ...cites, by: old }, own], [], { aliases }).transfers).toEqual([]);
    expect(run([{ ...source, by: old }, cites, own], [], { aliases }).transfers).toEqual([]);
  });

  it('does not take a typed name for an author', () => {
    const typed = author(FIRST_AGENT.actor, { origin: 'implicit' });
    const result = run([{ ...source, by: typed }, cites]);
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['author-unverified']);
  });
});

describe('time', () => {
  it('leaves out a use recorded before its source', () => {
    const result = run([{ ...source, t: '2026-12-01T11:00:00Z' }, cites]);
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['out-of-order']);
  });

  it('does not show a line to a read before it was written', () => {
    const result = run([source], [readBy('2026-12-01T08:00:00.000Z')]);
    expect(result).toEqual({ transfers: [], gaps: [] });
  });

  it('looks at nothing after the cutoff, replacements included', () => {
    const early = classifyTransfers(HANDOFF, { asOf: '2026-12-03T10:05:30Z' });
    expect(early.transfers.map((t) => t.kind)).toEqual(['read', 'read', 'read', 'citation']);
    expect(early.gaps).toEqual([]);
    expect(classifyTransfers(HANDOFF, { asOf: '2026-12-02' }).transfers).toEqual([]);
    expect(classifyTransfers(HANDOFF, { asOf: '2026-12-03' }).transfers).toHaveLength(5);
  });

  it('holds a stamp against a day, and says when it cannot be held against a time', () => {
    const stamped: StoryLine = { ...cites, stamp: '2026-12-01' };
    delete stamped.t;
    expect(run([source, stamped], [], { asOf: '2026-12-01' }).transfers).toMatchObject([
      { time: { at: '2026-12-01', basis: 'stamp' } },
    ]);
    expect(run([source, stamped], [], { asOf: '2026-11-30' }).transfers).toEqual([]);
    const result = run([source, stamped], [], { asOf: '2026-12-01T12:00:00Z' });
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['time-unclear']);
  });

  it('tells of no note by a line in it from after the cutoff', () => {
    const stamped: StoryLine = { ...source, stamp: '2026-12-02' };
    delete stamped.t;
    const late: StoryLine = {
      ...cites,
      text: 'See [[Launch]]',
      t: '2026-12-01T20:00:00Z',
      points: [{ name: 'mentions', to: { note: LAUNCH } }],
    };
    expect(reasons(run([stamped, late]))).toEqual(['names-note-only']);
    expect(run([stamped, late], [], { asOf: '2026-12-01' })).toEqual({ transfers: [], gaps: [] });
  });

  it('leaves out a use whose source is dated after the cutoff', () => {
    // The stamp's day may have begun, somewhere, when the citation was written.
    const stamped: StoryLine = { ...source, stamp: '2026-12-02' };
    delete stamped.t;
    const late: StoryLine = { ...cites, t: '2026-12-01T20:00:00Z' };
    expect(run([stamped, late]).transfers).toHaveLength(1);
    expect(run([stamped, late], [], { asOf: '2026-12-01' }).transfers).toEqual([]);
    const read = [readBy('2026-12-01T20:00:00.000Z', { names: [A] })];
    expect(run([stamped], read).transfers).toHaveLength(1);
    expect(run([stamped], read, { asOf: '2026-12-01' }).transfers).toEqual([]);
  });

  it('refuses a cutoff that is no time', () => {
    expect(() => run([source], [], { asOf: 'yesterday' })).toThrow(RangeError);
    for (const asOf of ['2026-02-30', '2026-02-30T12:00:00Z', '2026-12-01T10:00:00', '2026-12']) {
      expect(() => run([source], [], { asOf })).toThrow(RangeError);
    }
    expect(run([source, cites], [], { asOf: '2026-12-01T12:00:01+02:00' }).transfers).toHaveLength(
      1,
    );
  });
});

describe('a source that is replaced', () => {
  const replacement = (t: string): StoryLine => ({
    id: A2,
    by: FIRST_AGENT,
    category: 'supersedes',
    text: `Use spaces [[Launch#^${A}]]`,
    t,
    points: [{ name: 'supersedes', to: A }],
  });

  it('is told apart by whether that was before or after the use', () => {
    const state = (t: string) => run([source, replacement(t), cites]).transfers[0]?.source.replaced;
    expect(state('2026-12-01T09:30:00Z')).toBe('before');
    expect(state('2026-12-01T10:30:00Z')).toBe('after');
    expect(state('2026-12-01T10:00:00Z')).toBe('unknown');
    const seen = run([source, replacement('2026-12-01T10:30:00Z'), cites], [], {
      asOf: '2026-12-01T10:15:00Z',
    });
    expect(seen.transfers).toMatchObject([{ source: { replaced: 'none' } }]);
    // The replacement was written somewhere in the second in which the cutoff falls.
    const unsure = run([source, replacement('2026-12-01T10:30:00Z'), cites], [], {
      asOf: '2026-12-01T10:30:00.100Z',
    });
    expect(unsure.transfers).toMatchObject([{ source: { replaced: 'unknown' } }]);
  });

  it('is not replaced yet when the receiver replaces it', () => {
    const result = run([source, { ...replacement('2026-12-01T10:00:00Z'), by: SECOND_AGENT }]);
    expect(result.transfers).toMatchObject([
      { kind: 'action', action: 'supersedes', source: { replaced: 'none' } },
    ]);
  });

  it('is not replaced again by a retry of that replacement', () => {
    const own = { ...replacement('2026-12-01T10:00:00Z'), by: SECOND_AGENT };
    const retry = { ...own, id: B2, stamp: '2026-12-02', t: '2026-12-02T10:00:00Z' };
    expect(run([source, own, retry]).transfers).toMatchObject([
      { source: { replaced: 'none' }, repeats: 1 },
    ]);
  });

  it('is not known when the source was not read', () => {
    const input = story([source, cites]);
    const { transfers } = classifyTransfers({ ...input, reads: [] });
    expect(transfers[0]?.source.replaced).toBe('unknown');
  });
});

describe('what the viewer may not read', () => {
  const HIDDEN = 'team/secret';

  it.each(['source', 'destination'])('takes the whole transfer away with its %s', (side) => {
    const hide = (line: StoryLine): StoryLine => ({ ...line, vault: HIDDEN });
    const lines = side === 'source' ? [hide(source), cites] : [source, hide(cites)];
    const calls =
      side === 'source' ? [readBy('2026-12-01T09:30:00.000Z', { vault: HIDDEN, names: [A] })] : [];
    const input = story(lines, calls);
    expect(classifyTransfers({ ...input, readable: [VAULT, HIDDEN] }).transfers).not.toEqual([]);
    const result = classifyTransfers(input);
    // Not a transfer, not a count, not a name: the same as if the hidden line did not exist.
    const without = story(side === 'source' ? [cites] : [source]);
    expect(result).toEqual(classifyTransfers(without));
    expect(result.transfers).toEqual([]);
    expect(JSON.stringify(result)).not.toContain('secret');
  });

  it('does not tell of a write to a hidden vault after a read', () => {
    // Two days later, so that its stamp alone tells that it followed the read.
    const t = '2026-12-03T10:00:00Z';
    const hidden: StoryLine = { ...cites, t, vault: HIDDEN, text: 'Private', points: [] };
    const input = story([source, hidden], [readBy('2026-12-01T09:30:00.000Z')]);
    for (const part of [input, { ...input, writes: [] }]) {
      expect(classifyTransfers(part).gaps.map((gap) => gap.reason)).not.toContain(
        'write-names-nothing',
      );
    }
    expect(classifyTransfers({ ...input, readable: [VAULT, HIDDEN] }).gaps).toHaveLength(1);
  });

  it('goes as soon as access does', () => {
    expect(classifyTransfers({ ...HANDOFF, readable: [] })).toEqual({ transfers: [], gaps: [] });
  });

  it('does not tell that a hidden line replaced the source', () => {
    const input = story([source, cites]);
    const reads = (input.reads ?? []).map((read) => ({
      ...read,
      lines: (read.lines ?? []).map((line) => ({
        ...line,
        superseded_by: [{ vault: HIDDEN, note: 'n.md', checksum: 'sha256:0', line_id: A2 }],
      })),
    }));
    const result = classifyTransfers({ ...input, reads });
    expect(JSON.stringify(result)).not.toContain('secret');
    expect(result.transfers[0]?.source.replaced).toBe('none');
  });
});

describe('partial history', () => {
  it('does not date a line by a call that wrote it again', () => {
    // Cited, then read, then the same append again in that session. The write log and the
    // trace no longer have the first append.
    const input = story([source, cites], [readBy('2026-12-01T10:01:00.000Z', { session: 's-b' })]);
    const reads = input.reads?.map((read) => ({
      ...read,
      lines: (read.lines ?? []).map((line) =>
        line.loc.line_id === B ? { ...line, write_id: 's-b.1' } : line,
      ),
    }));
    const [read] = input.calls ?? [];
    const again = {
      seq: 9,
      t: '2026-12-01T10:02:00.000Z',
      session: 's-b',
      tool: 'note_append',
      ok: true,
      ms: 2,
      write: { vault: VAULT, note: LOG, line_ids: [B] },
    };
    const { transfers } = classifyTransfers({
      ...input,
      writes: input.writes?.filter((write) => write.note !== LOG),
      reads,
      calls: read ? [read, again] : [],
    });
    expect(transfers.filter((t) => t.kind === 'citation')).toMatchObject([
      { destination: { line_id: B }, strength: 'named', time: { basis: 'stamp' } },
    ]);
  });

  it('dates a write by the first call in its logged second, in any order of the calls', () => {
    const input = story([source, cites]);
    const session = input.writes?.find((write) => write.note === LOG)?.write_id.split('.')[0] ?? '';
    const call = (seq: number, t: string) => ({
      seq,
      t,
      session,
      tool: 'note_append',
      ok: true,
      ms: 2,
      write: { vault: VAULT, note: LOG, line_ids: [B] },
    });
    // The last is of before the logged second: another write, whatever came first in the list.
    const calls = [
      call(2, '2026-12-01T10:00:00.300Z'),
      call(3, '2026-12-01T10:00:00.700Z'),
      call(1, '2026-12-01T09:00:00.000Z'),
    ];
    for (const order of [calls, [...calls].reverse()]) {
      expect(classifyTransfers({ ...input, calls: order }).transfers).toMatchObject([
        { time: { at: '2026-12-01T10:00:00.300Z', basis: 'trace' } },
      ]);
    }
  });

  it('holds a write that ran into the next second to the second it was logged in', () => {
    const next = { ...source, id: A2, text: 'Use spaces', category: 'supersedes' };
    const input = story([
      source,
      cites,
      { ...next, t: '2026-12-01T10:00:01Z', points: [{ name: 'supersedes', to: A }] },
    ]);
    const writes = input.writes ?? [];
    const session = writes.find((write) => write.note === LOG)?.write_id.split('.')[0] ?? '';
    const append = (t: string, ms: number) => ({
      seq: 1,
      t,
      session,
      tool: 'note_append',
      ok: true,
      ms,
      write: { vault: VAULT, note: LOG, line_ids: [B] },
    });
    const at = (calls: ReturnType<typeof append>[], asOf?: string) =>
      classifyTransfers({ ...input, calls }, { asOf });
    // Logged at 10:00:00, finished ten milliseconds into the next second.
    const late = [append('2026-12-01T10:00:01.010Z', 30)];
    const cited = { kind: 'citation', time: { at: '2026-12-01T10:00:00.999Z', basis: 'trace' } };
    // The trace takes nothing from what the write log shows alone.
    for (const calls of [[], late]) {
      const { transfers, gaps } = at(calls, '2026-12-01T10:00:00.999Z');
      expect(transfers).toHaveLength(1);
      expect(gaps).toEqual([]);
    }
    expect(at(late, '2026-12-01T10:00:00.999Z').transfers).toMatchObject([cited]);
    // Nor the order with what came in the next second.
    expect(at(late).transfers).toMatchObject([{ ...cited, source: { replaced: 'after' } }]);

    // One that began in the second before is held to its start.
    const early = [append('2026-12-01T10:00:00.010Z', 30)];
    expect(at(early, '2026-12-01T10:00:00.010Z').transfers).toMatchObject([
      { time: { at: '2026-12-01T10:00:00.010Z' } },
    ]);
    expect(at(early, '2026-11-30').transfers).toEqual([]);
    expect(at(early, '2026-12-01T09:59:59.999Z')).toEqual(at([], '2026-12-01T09:59:59.999Z'));
  });

  it('does not say that a line names nothing when the line it names has no record', () => {
    const other: StoryLine = { ...source, id: B2, note: 'other.md' };
    const names: StoryLine = {
      ...cites,
      text: `See [[Other#^${B2}]]`,
      points: [{ name: 'mentions', to: B2 }],
    };
    const input = story([source, other, names], [readBy('2026-12-01T09:30:00.000Z')]);
    const result = classifyTransfers({
      ...input,
      writes: input.writes?.filter((write) => write.note !== 'other.md'),
      reads: input.reads?.filter((read) => 'note' in read.loc && read.loc.note !== 'other.md'),
    });
    expect(reasons(result)).toEqual(['line-unknown']);
  });

  it('tells of the lines not asked about that were there at the cutoff', () => {
    const notAsked = [A, B].map((line_id) => ({
      vault: VAULT,
      note: line_id === A ? LAUNCH : LOG,
      line_id,
    }));
    const input = { ...story([source, { ...cites, points: [], text: 'Mine' }]), notAsked };
    const count = (asOf?: string) =>
      classifyTransfers(input, { asOf }).gaps.map((gap) => [gap.reason, gap.count]);
    expect(count()).toEqual([['served-not-asked', 2]]);
    expect(count('2026-12-01T09:30:00Z')).toEqual([['served-not-asked', 1]]);
    expect(count('2026-11-30')).toEqual([]);
  });

  it('does not say that a line names nothing when only some of its pointers were followed', () => {
    const earlier: StoryLine = {
      ...cites,
      id: B2,
      text: 'Mine',
      points: [],
      t: '2026-12-01T09:10:00Z',
    };
    const both: StoryLine = {
      ...cites,
      text: `After [[Log#^${B2}]] and [[Launch#^${A}]]`,
      points: [
        { name: 'mentions', to: B2 },
        { name: 'mentions', to: A },
      ],
    };
    const input = story([source, earlier, both], [readBy('2026-12-01T09:30:00.000Z')]);
    const links = input.links?.filter((link) => 'note' in link.to && link.to.line_id !== A) ?? [];
    const { transfers, gaps } = classifyTransfers({ ...input, links });
    expect(transfers.map((t) => t.kind)).toEqual(['read']);
    expect(gaps.map((gap) => gap.reason)).toEqual(['pointer-unresolved']);
  });

  it('says that there was no trace', () => {
    const input = story([source, cites]);
    const result = classifyTransfers({ ...input, calls: undefined, missing: ['writes-partial'] });
    expect(result.transfers).toHaveLength(1);
    expect(result.gaps).toEqual([
      { reason: 'trace-missing', count: 0, examples: [] },
      { reason: 'writes-partial', count: 0, examples: [] },
    ]);
    expect(result.gaps.map(explainGap)[0]).toBe(
      'There is no trace of calls, so no read can be shown.',
    );
  });

  it('says which ends of a link were not found', () => {
    const input = story([source, cites], [readBy('2026-12-01T09:30:00.000Z', { names: [A] })]);
    const writes = (input.writes ?? []).filter((write) => write.note !== LAUNCH);
    const result = classifyTransfers({ ...input, reads: [], writes });
    expect(result.transfers).toEqual([]);
    expect(result.gaps).toEqual([
      {
        reason: 'line-unknown',
        count: 1,
        examples: [{ vault: VAULT, note: LAUNCH, line_id: A }],
      },
    ]);
  });

  it('does not take the name of a note for the use of its lines', () => {
    const named: StoryLine = {
      ...cites,
      text: 'See [[Launch]]',
      points: [{ name: 'mentions', to: { note: LAUNCH } }],
    };
    const result = run([source, named]);
    expect(result.transfers).toEqual([]);
    expect(reasons(result)).toEqual(['names-note-only']);
    // A line that names the note and one of its lines is a citation, and no gap.
    const both = { ...cites, points: [...(named.points ?? []), ...(cites.points ?? [])] };
    const cited = run([source, both]);
    expect(cited.transfers).toHaveLength(1);
    expect(cited.gaps).toEqual([]);
  });
});
