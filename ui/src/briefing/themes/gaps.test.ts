import { describe, expect, it } from 'vitest';

import type { Gap, Loaded } from '../load';
import { findGaps, type Checklist, type GapOptions } from './gaps';
import { DAY, SESSIONS, idOf, reading, type Extra, type Line } from './testing';

const gapsOf = (loaded: Loaded, options: Partial<GapOptions> = {}) =>
  findGaps(loaded, { day: DAY, ...options });
const verdicts = (loaded: Loaded, options: Partial<GapOptions> = {}) =>
  gapsOf(loaded, options).gaps.map(({ expectation, verdict }) => [expectation.text, verdict]);

const QUESTION = 'Which pump survives salty water?';
const ASK = `[question] ${QUESTION} #stated (by:noor 2026-03-01) (unsourced - owner fiat, a call) (2026-03-01)`;
const answer = (n: number, rest = `src:[[Test ${String(n)}]]`) =>
  `[fact] Pump ${'ABCDEFG'.charAt(n)} rusted in salty water after a week #stated (by:scout 2026-03-0${String(n + 1)}) ${rest}`;
const ask = (...lines: Line[]) => reading({ Pumps: [ASK, ...lines] });

describe('what evidence is held against', () => {
  it('nothing, where the project asks for nothing', () => {
    expect(gapsOf(reading(SESSIONS))).toEqual({
      gaps: [],
      covered: [],
      unchecked: [],
      excluded: 0,
      partial: false,
    });
  });

  it('a goal, an open question and a named checklist', () => {
    const checklists: Checklist[] = [
      { name: 'Season start', items: [{ id: 'nets', text: 'Hail nets checked' }] },
    ];
    const loaded = ask('[goal] Harvest without hired pickers #stated (by:noor 2026-03-01)');
    expect(verdicts(loaded, { checklists })).toEqual([
      ['Harvest without hired pickers', 'missing'],
      [QUESTION, 'missing'],
      ['Hail nets checked', 'missing'],
    ]);
  });

  it('not a question that was replaced, or one that ended', () => {
    expect(
      verdicts(reading({ A: [[ASK, { replacedBy: ['A:2'] }], '[fact] Pump B it is #stated'] })),
    ).toEqual([]);
    expect(
      verdicts(reading({ A: ['[question] @effective[2026-01-01,2026-02-01) Who mows? #stated'] })),
    ).toEqual([]);
  });

  it('a question copied to another note once', () => {
    expect(verdicts(reading({ A: [ASK], B: [ASK] }))).toHaveLength(1);
  });

  it('a question that is replaced only after the day shown', () => {
    const later = '[supersedes] @effective:2026-03-10 It is pump B #stated (by:noor 2026-03-02)';
    const loaded = reading({ Pumps: [[ASK, { replacedBy: ['Pumps:2'] }], later] });
    expect(verdicts(loaded, { day: '2026-03-04' })).toEqual([[QUESTION, 'missing']]);
    expect(verdicts(loaded)).toEqual([]);
  });

  it.each([
    ['without a date of effect', '[supersedes] Choose B #stated (by:noor 2026-03-10)'],
    [
      'and applies from before that day',
      '[supersedes] @effective:2026-03-02 Choose B #stated (by:noor 2026-03-10)',
    ],
  ])('a question whose replacement was written after the day shown, %s', (_, later) => {
    const loaded = reading({ Pumps: [[ASK, { replacedBy: ['Pumps:2'] }], later] });
    const [old, by] = loaded.notes[0]?.lines ?? [];
    // As the server answers: the replacement's start ends the line it replaces.
    if (old?.valid && by?.valid) old.valid.to = by.valid.from;
    expect(verdicts(loaded, { day: '2026-03-04' })).toEqual([[QUESTION, 'missing']]);
    expect(verdicts(loaded)).toEqual([]);
  });

  it('a word such as unknown is a word, though a line names no writer', () => {
    const lines = [
      '[question] Unknown risks? #stated (by:noor 2026-03-01)',
      '[fact] Budget risks increased #stated (by:noor 2026-03-02) src:[[Test 1]]',
      '[fact] Schedule risks went up #stated (by:noor 2026-03-03) src:[[Test 2]]',
      '[fact] Rain overnight #stated',
    ];
    expect(verdicts(reading({ A: lines }))).toEqual([['Unknown risks?', 'missing']]);
  });

  it('nothing that has no word to look for', () => {
    const { gaps, unchecked } = gapsOf(
      reading({ A: ['[question] Is it Noor? #stated (by:noor 2026-03-01)'] }),
    );
    expect(gaps).toEqual([]);
    expect(unchecked.map(({ text }) => text)).toEqual(['Is it Noor?']);
  });
});

describe('missing, stale and thin evidence are told apart', () => {
  it('missing: no line is about it', () => {
    expect(verdicts(ask('[fact] The pump is blue #stated src:[[Test 1]]'))).toEqual([
      [QUESTION, 'missing'],
    ]);
  });

  it.each<[string, Line, string]>([
    ['replaced', [answer(1), { replacedBy: ['Other:9'] }], 'a newer line replaces it'],
    [
      'ended',
      answer(1).replace('[fact]', '[fact] @effective[2026-01-01,2026-02-01)'),
      'it no longer applies',
    ],
    ['source not found', answer(1, 'src:[[Lost test]]'), 'the source it cites was not found'],
    [
      'code changed',
      [answer(1, 'code://example.test/a/b/c.rs@4f2a9c0d1e5b'), { drift: 'changed' }],
      'the code it cites changed',
    ],
  ])('stale: %s', (_, line, why) => {
    const [gap] = gapsOf(ask(line)).gaps;
    expect(gap).toMatchObject({ verdict: 'stale', sources: [], lines: [{ worth: 'stale', why }] });
  });

  it.each<[string, Line, string, string]>([
    ['one source of two', answer(1), 'counts', ''],
    [
      'no provenance tag',
      answer(1, '(unsourced - owner fiat, chat)').replace(' #stated', ''),
      'weak',
      'it does not say how it is known',
    ],
    ['a hunch', answer(1).replace('#stated', '#hunch'), 'weak', 'it is a hunch'],
    ['cites nothing', answer(1, ''), 'weak', 'it cites nothing and does not say where it was said'],
    [
      'a person who does not say where',
      answer(1, '').replace('by:scout', 'by:noor'),
      'weak',
      'it cites nothing and does not say where it was said',
    ],
    [
      'a person who does',
      answer(1, '(unsourced - owner fiat, chat)').replace('by:scout', 'by:noor'),
      'counts',
      '',
    ],
    [
      'starts later',
      answer(1).replace('[fact]', '[fact] @effective:2026-05-01'),
      'later',
      'it applies from a later day',
    ],
    [
      'an inference with a marker for a source',
      answer(1, '(unsourced - owner fiat, chat)').replace('#stated', '#inferred'),
      'weak',
      'it cites nothing and is not a person’s own statement',
    ],
  ])('thin: %s', (_, line, worth, why) => {
    const [gap] = gapsOf(ask(line)).gaps;
    expect(gap).toMatchObject({ verdict: 'thin', lines: [{ worth, why }] });
    expect(gap?.sources).toHaveLength(worth === 'counts' ? 1 : 0);
  });

  it('covered: two separate sources, not two lines of one', () => {
    expect(verdicts(ask(answer(1), answer(2, 'src:[[Test 1]]')))).toEqual([[QUESTION, 'thin']]);
    const { gaps, covered } = gapsOf(ask(answer(1), answer(2)));
    expect(gaps).toEqual([]);
    expect(covered.map(({ text }) => text)).toEqual([QUESTION]);
  });

  it('covered: by code that has not changed, and by a person’s own statement', () => {
    const code = answer(1, 'code://example.test/a/b/c.rs#Pump@4f2a9c0d1e5b');
    const person = answer(2, '(unsourced - owner fiat, chat)');
    expect(verdicts(ask(code, person))).toEqual([]);
    // Two places in one file are one source.
    expect(verdicts(ask(code, answer(2, 'code://example.test/a/b/c.rs#L4@4f2a9c0d1e5b')))).toEqual([
      [QUESTION, 'thin'],
    ]);
  });

  it('one person is one source, though an agent wrote the same down too', () => {
    const fiat = '(unsourced - owner fiat, a call)';
    const direct = answer(1, fiat).replace('by:scout', 'by:robin');
    expect(verdicts(ask(direct, answer(2, fiat)))).toEqual([[QUESTION, 'thin']]);
    expect(verdicts(ask(answer(1, fiat).replace('by:scout', 'by:noor'), answer(2, fiat)))).toEqual(
      [],
    );
  });

  it('a hunch that ended is a hunch, not evidence that went stale', () => {
    const ended = answer(1)
      .replace('#stated', '#hunch')
      .replace('[fact]', '[fact] @effective[2026-01-01,2026-02-01)');
    expect(gapsOf(ask(ended)).gaps[0]).toMatchObject({
      verdict: 'thin',
      lines: [{ why: 'it is a hunch' }],
    });
  });

  it('a result that was called off before it applied never was evidence', () => {
    const planned = (from: string): Line => [
      `[fact] @effective:${from} Bronze pump survives salty water #stated (by:scout 2026-03-01) src:[[Test 1]]`,
      { replacedBy: ['Pumps:3'] },
    ];
    const off = '[supersedes] Trial called off #stated (by:noor 2026-03-05) (2026-03-05)';
    const on = (day: string, from: string, extra: Extra = {}) => {
      const [text, more] = planned(from) as readonly [string, Extra];
      const notes = { Pumps: [ASK, [text, { ...more, ...extra }], off] as Line[] };
      const [gap] = gapsOf(reading(notes), { day }).gaps;
      return [gap?.verdict, gap?.lines[0]?.why];
    };
    const never = ['thin', 'a newer line replaced it before it applied'];
    // Also on the days between, and after the day it would have started.
    expect(on('2026-03-08', '2026-03-12')).toEqual(never);
    expect(on('2026-03-20', '2026-03-12')).toEqual(never);
    // It applied, if only on the day it was replaced.
    expect(on('2026-03-20', '2026-03-05')).toEqual(['stale', 'a newer line replaces it']);
    expect(on('2026-03-20', '2026-03-04')).toEqual(['stale', 'a newer line replaces it']);
  });

  it('nor was one whose code changed, when it was called off first', () => {
    const text =
      '[fact] @effective:2026-03-12 Bronze pump survives salty water #stated (by:scout 2026-03-01) code://pump.rs@a1b2c3d';
    const off = '[supersedes] Trial called off #stated (by:noor 2026-03-05) (2026-03-05)';
    const notes = {
      Pumps: [ASK, [text, { replacedBy: ['Pumps:3'], drift: 'changed' }], off] as Line[],
    };
    expect(gapsOf(reading(notes)).gaps[0]?.verdict).toBe('thin');
  });

  it('a checklist item says how many sources it needs', () => {
    const checklist = (sources: number) => [
      { name: 'Buying', items: [{ id: '1', text: 'Pump and salty water', sources }] },
    ];
    const loaded = reading({ A: [answer(1), answer(2)] });
    expect(verdicts(loaded, { checklists: checklist(1) })).toEqual([]);
    expect(verdicts(loaded, { checklists: checklist(3) })).toEqual([
      ['Pump and salty water', 'thin'],
    ]);
  });

  it('a dispute or another question is no evidence', () => {
    expect(
      verdicts(
        ask(
          answer(1).replace('[fact]', '[contradiction]'),
          answer(2).replace('[fact]', '[question]'),
        ),
      ),
    ).toContainEqual([QUESTION, 'missing']);
  });

  it('covered: by one line that cites a source and code, of which one part changed', () => {
    const [name] = ['code://example.test/a/b/c.rs@4f2a9c0d1e5b'];
    expect(verdicts(ask(answer(1, `${name} src:[[Test 1]]`)))).toEqual([]);
    const loaded = ask(answer(1, `${name} code://example.test/a/b/d.rs@4f2a9c0d1e5b`));
    loaded.notes[0]?.lines[1]?.anchors.splice(1, 1, {
      anchor: 'code://example.test/a/b/d.rs@4f2a9c0d1e5b',
      line: 2,
      drift: 'changed',
      basis: 'blob',
    });
    expect(gapsOf(loaded).gaps[0]).toMatchObject({
      verdict: 'thin',
      sources: [{ kind: 'code', title: 'example.test/a/b/c.rs' }],
    });
  });

  it('lines that point at a copy of the question, or at one with no word to look for', () => {
    const points = (note: string, n: number, shown = '') =>
      `[fact] Model B did [[${note}#^${idOf(note, 1)}${shown}]] #stated (by:scout 2026-03-04) src:[[Test ${String(n)}]]`;
    expect(verdicts(reading({ A: [ASK], B: [ASK, points('B', 1), points('B', 2)] }))).toEqual([]);
    const who = '[question] Is it Noor? #stated (by:noor 2026-03-01)';
    expect(verdicts(reading({ A: [who, points('A', 1, '|the question')] }))).toEqual([
      ['Is it Noor?', 'thin'],
    ]);
    const { covered } = gapsOf(reading({ A: [who, points('A', 1), points('A', 2)] }));
    expect(covered).toHaveLength(1);
  });

  it('a line that points at the question is about it, whatever its words', () => {
    const line = `[fact] Model B did [[Pumps#^${idOf('Pumps', 1)}]] #stated (by:scout 2026-03-04) src:[[Test 4]]`;
    expect(verdicts(ask(line))).toEqual([[QUESTION, 'thin']]);
  });
});

describe('an incomplete vault', () => {
  const short: Gap[] = [
    { kind: 'unread', count: 3, watched: 0 },
    { kind: 'listing', listed: 200, total: 900 },
    { kind: 'note', note: 'notes/Long.md', title: 'Long' },
    { kind: 'cut', what: 'listing' },
    { kind: 'cut', what: 'note', note: 'notes/Long.md' },
  ];

  it.each(short)('never calls a thing missing after a short reading: %o', (gap) => {
    const found = gapsOf(reading({ A: [ASK] }, [gap]));
    expect(found.partial).toBe(true);
    expect(found.gaps.map(({ verdict }) => verdict)).toEqual(['unknown']);
  });

  it('is not made incomplete by a review queue, which holds no lines of its own', () => {
    const gap: Gap = { kind: 'queue', queue: 'drift', read: 0, total: null };
    expect(gapsOf(reading({ A: [ASK] }, [gap])).partial).toBe(false);
  });

  it('says of a source that was not found only what the line itself cites', () => {
    const [gap] = gapsOf(ask(answer(1, 'src:[[Lost test]]'))).gaps;
    expect(JSON.stringify(gap)).not.toMatch(/Lost test|hidden|permission|access/);
  });
});

describe('what a person and the view leave out', () => {
  it('an expectation that holds an excluded topic', () => {
    expect(gapsOf(ask(), { excluded: ['salty water'] })).toMatchObject({ gaps: [], excluded: 1 });
  });

  it('the words of a line that holds one, and still counts the line', () => {
    const [gap] = gapsOf(ask(answer(1)), { excluded: ['rusted'] }).gaps;
    expect(gap).toMatchObject({ verdict: 'thin', lines: [], unshown: 1 });
    expect(gap?.sources).toHaveLength(1);
  });

  it('a question or a line from after the day shown', () => {
    expect(verdicts(ask(answer(1)), { day: '2026-02-28' })).toEqual([]);
    expect(verdicts(ask(answer(1)), { day: '2026-03-01' })).toEqual([[QUESTION, 'missing']]);
    // Replaced later than the day shown: it still held then.
    const later = answer(2).replace('[fact]', '[supersedes] @effective:2026-03-10');
    const loaded = ask([answer(1), { replacedBy: ['Pumps:3'] }], later);
    expect(gapsOf(loaded, { day: '2026-03-04' }).gaps[0]?.lines.map((l) => l.worth)).toEqual([
      'counts',
      'later',
    ]);
    expect(gapsOf(loaded).gaps[0]?.lines.map((l) => l.worth)).toEqual(['counts', 'stale']);
  });
});
