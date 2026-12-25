// What the private review is told of a project, held against lines written as notes write
// them. `../discover/testing.ts` has a whole project a real server answered for.

import { describe, expect, it } from 'vitest';

import type { NoteLoc, ObsLine } from '../../api/generated';
import { TODAY as DAY, WORDS, ternProject } from '../discover/testing';
import type { Gap, Loaded, LoadedNote } from '../load';
import { rulesOf, type Exclusions } from '../rediscovery/exclusions';
import { reviewInput, type ReviewInput } from './input';

const VAULT = 'team/tern';
const TODAY = '2026-12-10';

interface Told {
  /** Its text after the bullet. */
  text: string;
  written?: string | undefined;
  about?: string;
  category?: string;
  provenance?: ObsLine['provenance'];
  from?: string;
  to?: string;
  /** Ids of the lines that replace it, each `path#id`. */
  by?: string[];
  points?: ObsLine['pointers'];
  cites?: string[];
  unread?: boolean;
}

const locOf = (path: string, id: string, number?: number): NoteLoc => ({
  vault: VAULT,
  note: path,
  checksum: `sha256:${path}`,
  line_id: id,
  ...(number === undefined ? {} : { lines: [number, number] }),
});

function note(path: string, title: string, lines: Record<string, Told>): LoadedNote {
  const text = new Map<number, string>();
  return {
    vault: VAULT,
    path,
    title,
    text,
    lines: Object.entries(lines).map(([id, told], i) => {
      const category = told.category ?? 'decision';
      if (!told.unread) text.set(i + 1, `- [${category}] ${told.text} #stated`);
      return {
        loc: locOf(path, id, i + 1),
        category,
        provenance: told.provenance === undefined ? 'stated' : told.provenance,
        author: {
          id: 'a',
          kind: 'human',
          actor: 'person:alice',
          chain: ['person:alice'],
          owners: {},
          origin: 'record',
        } as unknown as ObsLine['author'],
        ...('written' in told ? {} : { written: '2026-12-08' }),
        ...(told.written === undefined ? {} : { written: told.written }),
        ...(told.about === undefined ? {} : { date: told.about }),
        ...(told.from === undefined
          ? {}
          : { valid: { from: told.from, ...(told.to === undefined ? {} : { to: told.to }) } }),
        sources: (told.cites ?? []).map((target) => ({ target, resolved: true })),
        pointers: told.points ?? [],
        anchors: [],
        ...(told.by
          ? {
              superseded_by: told.by.map((where) => {
                const [at = '', to = ''] = where.split('#');
                return locOf(at, to);
              }),
            }
          : {}),
      };
    }),
  };
}

const project = (notes: LoadedNote[], gaps: Gap[] = []): Loaded => ({
  scope: { vault: VAULT, folder: null },
  listed: [],
  folders: null,
  notes,
  review: { inference: [], drift: [] },
  gaps,
});

function input(
  loaded: Loaded,
  {
    left = {},
    topics = [],
    places,
    ...rest
  }: {
    left?: Exclusions;
    topics?: string[];
    places?: ReadonlyMap<string, string>;
    today?: string;
    fresh?: boolean;
  } = {},
): ReviewInput {
  const leftOut = { rules: rulesOf(left), topics, places };
  return reviewInput(loaded, { leftOut, today: TODAY, fresh: true, ...rest });
}
const told = (of: ReviewInput) => of.evidence.map(({ theme, summary }) => [theme, summary]);
/** Whether each line of a claim can be read, as `../../recap/periods` asks before it shows one. */
const shown = (of: ReviewInput) =>
  of.evidence
    .filter(({ sources, conflicts = [] }) =>
      [...sources, ...conflicts].every((loc) => of.readSource(loc) !== undefined),
    )
    .map(({ summary }) => summary);
const points = (type: 'contradicts' | 'endorses', target: string, line_id: string) => [
  { type, target, line_id, resolved: true },
];

describe('the claims', () => {
  it('has the decisions of a project, each on the day it was written down, with its line', async () => {
    const loaded = await ternProject();
    const { evidence, readSource, coverage } = input(loaded, { today: DAY });
    const [first] = evidence.filter(({ at }) => at >= '2026-12-07');
    expect(first).toMatchObject({
      theme: 'decision',
      origin: 'new',
      at: '2026-12-08',
      summary: WORDS.sailing,
    });
    const [loc] = first?.sources ?? [];
    if (!loc) throw new Error('no line');
    expect(readSource(loc)).toMatchObject({
      excerpt: expect.stringContaining(WORDS.sailing) as string,
      provenance: 'stated',
      title: 'Winter sailings',
      category: 'decision',
    });
    // Another version of the note, or another vault, is not what was read.
    expect(readSource({ ...loc, checksum: 'sha256:0' })).toBeUndefined();
    expect(readSource({ ...loc, vault: 'org' })).toBeUndefined();
    expect(coverage).toEqual({ from: '2025-03-04', through: DAY, complete: true });
  });

  it('tells a line that replaced another once, as a change of mind, with both lines', () => {
    const of = input(
      project([
        note('a.md', 'A', {
          old: { text: 'Boats leave at six', from: '2026-01-01', by: ['b.md#new'] },
          asked: { text: 'Who sails?', category: 'question', by: ['b.md#answer'] },
        }),
        note('b.md', 'B', {
          new: { text: 'Boats leave at seven, replaces [[A#^old|six]]', from: '2026-12-08' },
          answer: { text: 'Mira sails', from: '2026-12-08' },
        }),
      ]),
    );
    expect(told(of).sort()).toEqual([
      ['decision', 'Mira sails'],
      ['view', '“Boats leave at six” was replaced by “Boats leave at seven, replaces six”'],
    ]);
    const view = of.evidence.find(({ theme }) => theme === 'view');
    expect(view?.sources.map(({ line_id }) => line_id)).toEqual(['old', 'new']);
  });

  it.each<[string, Told]>([
    ['an inference', { text: 'x', provenance: 'inferred' }],
    ['a line without a tag', { text: 'x', provenance: null }],
    ['a fact', { text: 'x', category: 'fact' }],
    ['a decision that is over', { text: 'x', from: '2026-01-01', to: '2026-12-09' }],
    ['a decision a line elsewhere replaced', { text: 'x', by: ['away.md#gone'] }],
    ['a line whose words were not read', { text: 'x', unread: true }],
  ])('leaves out %s', (_, line) => {
    expect(told(input(project([note('a.md', 'A', { a: line })])))).toEqual([]);
  });

  it('has a decision that starts later as one, and not as a change that has happened', () => {
    const of = input(
      project([
        note('a.md', 'A', {
          old: { text: 'Six', from: '2026-01-01', by: ['a.md#new'] },
          new: { text: 'Seven', from: '2027-01-01' },
        }),
      ]),
    );
    expect(told(of).sort()).toEqual([
      ['decision', 'Seven'],
      ['decision', 'Six'],
    ]);
  });

  it('calls what is about a time long before it an import', () => {
    const of = input(
      project([
        note('a.md', 'A', {
          fresh: { text: 'New', about: '2026-12-01' },
          brought: { text: 'Old', about: '2026-11' },
          year: { text: 'Older', about: '2025' },
        }),
      ]),
    );
    expect(Object.fromEntries(of.evidence.map((e) => [e.summary, e.origin]))).toEqual({
      New: 'new',
      Old: 'new',
      Older: 'import',
    });
  });

  it('puts first what others endorse, then what cites something, then the newest', () => {
    const lines = {
      plain: { text: 'Plain', written: '2026-12-10' },
      older: { text: 'Older', written: '2026-12-07' },
      cited: { text: 'Cited', written: '2026-12-07', cites: ['Survey'] },
      endorsed: { text: 'Endorsed', written: '2026-12-07' },
      nod: { text: 'Yes', category: 'fact', points: points('endorses', 'a', 'endorsed') },
    };
    const expected = ['Endorsed', 'Cited', 'Plain', 'Older'];
    const summaries = (of: ReviewInput) => of.evidence.map(({ summary }) => summary);
    expect(summaries(input(project([note('a.md', 'A', lines)])))).toEqual(expected);
    // In whatever order the lines came.
    const turned = Object.fromEntries(Object.entries(lines).reverse());
    expect(summaries(input(project([note('a.md', 'A', turned)])))).toEqual(expected);
  });

  it('carries every open objection, by whatever name it calls the note', () => {
    for (const target of ['Boats', 'boats', 'fleet/boats', 'fleet/boats.md']) {
      const objection = { text: 'No', category: 'contradiction' };
      const of = input(
        project([
          note('fleet/boats.md', 'Boats', { a: { text: 'Paint them red' } }),
          note('b.md', 'B', {
            open: { ...objection, points: points('contradicts', target, 'a') },
            over: { ...objection, points: points('contradicts', target, 'a'), by: ['b.md#s'] },
            s: { text: 'Settled', category: 'fact' },
          }),
        ]),
      );
      expect(of.evidence[0]?.conflicts?.map(({ line_id }) => line_id)).toEqual(['open']);
    }
  });

  it('withholds a claim against which stands a line whose words were not read', () => {
    const of = input(
      project([
        note('a.md', 'A', {
          a: { text: 'Paint them red' },
          no: {
            text: 'No',
            category: 'contradiction',
            unread: true,
            points: points('contradicts', 'A', 'a'),
          },
        }),
      ]),
    );
    expect(of.evidence).toHaveLength(1);
    expect(shown(of)).toEqual([]);
  });
});

describe('what it covers', () => {
  const one = [note('a.md', 'A', { a: { text: 'x', written: '2026-11-02' } })];

  it('is whole only when nothing that holds lines was missed', () => {
    const complete = (gaps: Gap[], fresh = true) =>
      input(project(one, gaps), { fresh }).coverage.complete;
    expect(complete([])).toBe(true);
    expect(complete([], false)).toBe(false);
    expect(complete([{ kind: 'unread', count: 1, watched: 0 }])).toBe(false);
    expect(complete([{ kind: 'cut', what: 'note' }])).toBe(false);
    // The review queue holds no line that is not in a note.
    expect(complete([{ kind: 'queue', queue: 'drift', read: 0, total: null }])).toBe(true);
    expect(complete([{ kind: 'cut', what: 'inference' }])).toBe(true);
  });

  it.each([undefined, '2026-12', '2026-12-11'])(
    'is not whole while a decision has no day up to today: %s',
    (written) => {
      const of = input(project([...one, note('b.md', 'B', { b: { text: 'y', written } })]));
      expect(told(of)).toEqual([['decision', 'x']]);
      expect(of.coverage).toEqual({ from: '2026-11-02', through: TODAY, complete: false });
    },
  );

  it('is of today alone while no line has a day', () => {
    const { coverage } = input(project([]));
    expect(coverage).toEqual({ from: TODAY, through: TODAY, complete: true });
  });
});

describe('what the person left out', () => {
  const places = new Map([
    ['a.md', 'A'],
    ['pay/raise.md', 'Raise'],
    ['b.md', 'B'],
    ['sources/pay/talk.md', 'Talk'],
  ]);
  const loaded = project([
    note('a.md', 'A', {
      plain: { text: 'Paint the ramp' },
      cites: { text: 'Buy lamps', cites: ['Talk'] },
      links: { text: 'As in [[Raise]]' },
      old: { text: 'Old wage', from: '2026-01-01', by: ['pay/raise.md#new'] },
      disputed: { text: 'Hire two' },
    }),
    note('pay/raise.md', 'Raise', {
      new: { text: 'New wage', from: '2026-12-08' },
      no: {
        text: 'Not two',
        category: 'contradiction',
        points: points('contradicts', 'A', 'disputed'),
      },
    }),
  ]);

  it('takes along every claim it bears on, and says that not all is covered', () => {
    expect(shown(input(loaded)).sort()).toEqual([
      'As in Raise',
      'Buy lamps',
      'Hire two',
      'Paint the ramp',
      '“Old wage” was replaced by “New wage”',
    ]);
    const of = input(loaded, { left: { folders: ['pay', 'sources/pay'] }, places });
    // What links to it is told by its `cites`, which the review holds against the rules.
    expect(shown(of).sort()).toEqual(['As in Raise', 'Paint the ramp']);
    const links = of.evidence.find(({ summary }) => summary === 'As in Raise')?.sources[0];
    if (!links) throw new Error('no line');
    expect(of.readSource(links)?.cites).toContainEqual({ note: 'pay/raise.md', title: 'Raise' });
    expect(of.coverage.complete).toBe(false);
    expect(of.milestones?.history.notes.complete).toBe(false);
    const counted = (review: ReviewInput) =>
      review.milestones?.history.notes.records.find(({ path }) => path === 'pay/raise.md')?.lines;
    expect(counted(input(loaded))).toHaveLength(2);
    expect(counted(of)).toEqual([]);
  });

  it('does not cover all when a line only links to something left out elsewhere', () => {
    const only = (text: string) =>
      input(project([note('a.md', 'A', { a: { text } })]), { left: { folders: ['pay'] }, places })
        .coverage.complete;
    expect(only('As in [[Raise]]')).toBe(false);
    expect(only('As in [[B]]')).toBe(true);
  });

  it('asks nothing of a link while nothing is left out', () => {
    const loaded = project([note('a.md', 'A', { a: { text: 'See [[Nowhere]]' } })]);
    expect(input(loaded, { places }).coverage.complete).toBe(true);
    expect(input(loaded, { left: { folders: ['pay'] }, places }).coverage.complete).toBe(false);
  });

  it('takes the server’s word for a pointer that leads to no note', () => {
    const gone = { type: 'relates_to', target: 'Gone', line_id: 'x', resolved: false };
    const loaded = project([
      note('a.md', 'A', { a: { text: 'As in [[Gone#^x]]', points: [gone as never] } }),
    ]);
    const of = input(loaded, { left: { folders: ['pay'] }, places });
    const [loc] = of.evidence[0]?.sources ?? [];
    if (!loc) throw new Error('no line');
    expect(of.readSource(loc)?.cites).toEqual([{ note: 'Gone', title: 'Gone' }]);
    expect(of.coverage.complete).toBe(true);
  });

  it('names no folder of which every line was left out', () => {
    const topics = (left: Exclusions) =>
      input(loaded, { left, places }).milestones?.topics?.map(({ label }) => label);
    expect(topics({})).toContain('pay');
    expect(topics({ notes: ['pay/raise.md'] })).not.toContain('pay');
  });

  it('leaves out an excluded topic', () => {
    expect(shown(input(loaded, { topics: ['ramp'] }))).not.toContain('Paint the ramp');
    expect(shown(input(loaded, { topics: ['ramp'] }))).toContain('Buy lamps');
  });

  it('says of a citation that nobody can place that it is not known', () => {
    const of = input(loaded);
    const cites = of.evidence.find(({ summary }) => summary === 'Buy lamps')?.sources[0];
    if (!cites) throw new Error('no line');
    expect(of.readSource(cites)?.cites).toEqual([{ note: undefined, title: undefined }]);
  });

  it('gives the milestones the notes that are only cited, without a line', () => {
    const records = input(loaded, { left: { notes: ['b.md'] }, places }).milestones?.history.notes
      .records;
    expect(records?.map(({ path, lines }) => [path, lines.length])).toEqual([
      ['a.md', 5],
      ['pay/raise.md', 2],
      ['b.md', 0],
      ['sources/pay/talk.md', 0],
    ]);
  });
});
