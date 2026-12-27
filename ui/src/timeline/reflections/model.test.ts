import { describe, expect, it } from 'vitest';

import type { NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import { ORCHARD_READS, ORCHARD_TODAY } from './example/orchard';
import { reflect, verdictOf, type Entry } from './model';
import { TODAY, VAULT, made, noteLoc, text, type Made } from './testing';

const A = 'aaaaaaaaaaaa';
const B = 'bbbbbbbbbbbb';
const C = 'cccccccccccc';
const D = 'dddddddddddd';
const at = (id: string, title = 'yard') => `[[${title}#^${id}]]`;

const of = (lines: readonly Made[], today = TODAY) =>
  reflect({ reads: made({ 'yard.md': lines }), today });
const ids = (entries: readonly Entry[]) => entries.map((e) => e.line.loc.line_id);
const words = (e: Entry | undefined) => e?.raw ?? '';

describe('the orchard, as a real server answered it', () => {
  const orchard = reflect({ reads: ORCHARD_READS, today: ORCHARD_TODAY });
  const change = (word: string) => orchard.changes.find((c) => words(c.before).includes(word));

  it('shows an explicit reversal as the person’s own', () => {
    const card = change('by hand');
    expect(card).toMatchObject({ claim: 'person', disputes: [], rivals: 0 });
    expect(words(card?.after)).toContain('We do not water by hand any more');
  });

  it('keeps when late evidence was known apart from when it holds', () => {
    const { line } = change('frost')?.after ?? {};
    expect(line).toMatchObject({
      date: '2026-03-20',
      valid: { from: '2026-03-20' },
      written: '2026-06-25',
    });
  });

  it('does not take one person’s correction for another’s change of mind, and keeps the dispute', () => {
    const card = change('bees');
    expect(card?.claim).toBe('people');
    expect(card?.disputes).toHaveLength(1);
    expect(card?.disputes[0]?.against).toBe('after');
  });

  it('withholds an agent’s inference and a change whose source was withdrawn', () => {
    expect(orchard.changes).toHaveLength(3);
    expect(orchard.withheld.map((w) => [words(w.before).slice(2, 30), w.why])).toEqual([
      ['[fact] The barn roof lasts a', 'after-unsupported'],
      ['[decision] The cider press s', 'after-not-stated'],
    ]);
  });

  it('puts partial and unclear outcomes beside their predictions', () => {
    expect(orchard.predictions.map((p) => [p.result, p.period])).toEqual([
      ['partly', { from: '2026-09-01', to: '2026-10-01' }],
      ['unclear', 'none'],
    ]);
  });

  it('leaves the rest unknown, with the outcomes it does not count', () => {
    expect(orchard.open.map((o) => [words(o.prediction).slice(47, 70), o.why])).toHaveLength(3);
    const why = (word: string) => {
      const card = orchard.open.find((o) => words(o.prediction).includes(word));
      return [card?.why, card?.aside.map((a) => a.why)];
    };
    expect(why('new shed')).toEqual(['no-outcome', []]);
    expect(why('August market')).toEqual(['none-qualifies', ['unsupported']]);
    expect(why('road')).toEqual(['none-qualifies', ['not-stated']]);
  });

  it('reads every line and note', () => {
    expect(orchard.unlinked).toEqual([]);
    expect(orchard.incomplete).toEqual([]);
  });
});

describe('changes of position', () => {
  const before = { id: A, text: text('[decision] Paint it red', '2026-01-02') };
  const after = (tag = '#stated') => ({
    id: B,
    text: text(`[supersedes] Paint it blue, replaces ${at(A)}`, '2026-02-02', tag),
  });

  it('speaks for a person only when both lines are their own statements on record', () => {
    const claim = (one: Partial<Made>, two: Partial<Made>) =>
      of([
        { ...before, ...one },
        { ...after(), ...two },
      ]).changes.map((c) => c.claim);
    expect(claim({}, {})).toEqual(['person']);
    expect(claim({}, { by: 'person:ben' })).toEqual(['people']);
    expect(claim({}, { by: 'agent:scout' })).toEqual(['record']);
    expect(claim({ by: 'agent:scout' }, {})).toEqual(['record']);
    const [line] = made({ 'yard.md': [before] })[0]?.lines ?? [];
    if (!line) throw new Error('no line');
    const named = { author: { ...line.author, origin: 'implicit', kind: 'unknown' } } as const;
    expect(claim({ record: named }, {})).toEqual(['record']);
    // A root's config can give the kind of a name that no author record backs.
    const legacy = { author: { ...line.author, origin: 'implicit' } } as const;
    expect(claim({ record: legacy }, {})).toEqual(['record']);
    const mixed = { author: { ...line.author, kind: 'mixed' } } as const;
    expect(claim({}, { record: mixed })).toEqual(['record']);
  });

  it.each(['#inferred', '#hunch', ''])('withholds a replacement tagged "%s"', (tag) => {
    const { changes, withheld } = of([before, after(tag)]);
    expect(changes).toEqual([]);
    expect(withheld.map((w) => w.why)).toEqual(['after-not-stated']);
  });

  it('withholds the replacement of an inference', () => {
    const guess = { id: A, text: text('[fact] It is red', '2026-01-02', '#inferred') };
    expect(of([guess, after()]).withheld.map((w) => w.why)).toEqual(['before-not-stated']);
  });

  it('withholds a line that says the same with other dates', () => {
    const same = {
      id: B,
      text: text(`[supersedes] Paint it red, replaces ${at(A)}`, '2026-02-02'),
    };
    expect(of([before, same]).withheld.map((w) => w.why)).toEqual(['same-words']);
  });

  it('keeps a person’s own statement when its source is withdrawn, and names the source', () => {
    const gone = { sources: [{ target: 'Log', resolved: false }] };
    const [card] = of([before, { ...after(), record: gone }]).changes;
    expect(card?.after).toMatchObject({ support: 'withdrawn', missing: ['Log'] });
    const agent = { by: 'agent:scout' };
    const why = (one: Partial<Made>, two: Partial<Made>) =>
      of([
        { ...before, ...agent, ...one },
        { ...after(), ...agent, ...two },
      ]).withheld.map((w) => w.why);
    expect(why({}, { record: gone })).toEqual(['after-unsupported']);
    expect(why({ record: gone }, {})).toEqual(['before-unsupported']);
    expect(why({}, { record: { sources: [] } })).toEqual(['after-unsupported']);
    // Each line is held to its own evidence: a person's own statement needs none.
    const mixed = (one: Partial<Made>, two: Partial<Made>) =>
      of([
        { ...before, ...one },
        { ...after(), ...two },
      ]).withheld.map((w) => w.why);
    expect(mixed(agent, { record: gone })).toEqual([]);
    expect(mixed({ record: gone }, agent)).toEqual([]);
    expect(mixed({}, { ...agent, record: gone })).toEqual(['after-unsupported']);
    // One source of two is enough, and is still said to be missing.
    const half = { sources: [...gone.sources, { target: 'Diary', resolved: true }] };
    expect(why({}, { record: half })).toEqual([]);
  });

  it('does not take what the server cut from a line for evidence', () => {
    const cut = { cut: true, sources: [{ target: 'Log', resolved: false }] } as const;
    const agent = { ...after(), by: 'agent:scout' };
    const why = (record: Partial<ObsLine>) =>
      of([before, { ...agent, record }]).withheld.map((w) => w.why);
    expect(why({ cut: true, sources: [] })).toEqual(['after-unsupported']);
    expect(why({ ...cut, sources: [...cut.sources] })).toEqual(['after-unsupported']);
    expect(why({ cut: true })).toEqual([]);
  });

  it('gives one card for the replacements that were not read', () => {
    const by = [noteLoc('other.md', B, 3), noteLoc('other.md', C, 4)];
    expect(of([{ ...before, record: { superseded_by: by } }]).withheld).toHaveLength(1);
  });

  it('counts code that can be opened as evidence, and code that cannot as none', () => {
    const anchored = (drift: 'gone' | 'unresolved') => ({
      by: 'agent:scout',
      record: {
        sources: [],
        anchors: [
          { anchor: `code://x/y/z/a@${'1'.repeat(40)}`, line: 4, drift, basis: 'blob' as const },
        ],
      },
    });
    expect(of([before, { ...after(), ...anchored('gone') }]).changes).toHaveLength(1);
    expect(of([before, { ...after(), ...anchored('unresolved') }]).changes).toEqual([]);
  });

  it('says when a replacement was not read, and names none of another vault', () => {
    const loc = noteLoc('other.md', B, 3);
    const unread = of([{ ...before, record: { superseded_by: [loc] } }]);
    expect(unread.withheld).toMatchObject([{ why: 'unread', after: undefined }]);
    const elsewhere = { superseded_by: [{ ...loc, vault: 'person/ben' }] };
    const none = of([{ ...before, record: elsewhere }]);
    expect([none.changes, none.withheld]).toEqual([[], []]);
  });

  it('counts every other line that replaces the same one', () => {
    const other = (tag?: string) => ({
      id: C,
      text: text(`[supersedes] Paint it green, replaces ${at(A)}`, '2026-03-02', tag),
    });
    const rivals = (more: Made) => of([before, after(), more]).changes.map((c) => c.rivals);
    expect(rivals(other())).toEqual([1, 1]);
    expect(rivals(other('#inferred'))).toEqual([1]);
  });

  it('shows each step of a chain, newest first, and that the middle was replaced', () => {
    const third = {
      id: C,
      text: text(`[supersedes] Paint it green, replaces ${at(B)}`, '2026-03-02'),
    };
    const { changes } = of([before, after(), third]);
    expect(changes.map((c) => ids([c.before, c.after]))).toEqual([
      [B, C],
      [A, B],
    ]);
    expect(changes[1]?.after.standing.state).toBe('replaced');
  });

  it('shows open objections to either line, and none that was replaced or is over', () => {
    const objection = {
      id: C,
      text: text(`[contradiction] Red fades ${at(A)}`, '2026-01-10'),
      by: 'person:ben',
    };
    const withIt = of([before, after(), objection]);
    expect(withIt.changes[0]?.disputes.map((d) => [d.against, ...ids([d.entry])])).toEqual([
      ['before', C],
    ]);
    const settled = {
      id: D,
      text: text(`[supersedes] Red holds after all, replaces ${at(C)}`, '2026-01-20'),
    };
    expect(of([before, after(), objection, settled]).changes.map((c) => c.disputes)).toEqual([
      [],
      [],
    ]);
    // An agent's inference settles no disagreement, nor does a line that was not read.
    const guessed = { ...settled, text: settled.text.replace('#stated', '#inferred') };
    expect(of([before, after(), objection, guessed]).changes[0]?.disputes).toHaveLength(1);
    const baseless = { ...settled, by: 'agent:scout', record: { sources: [] } };
    expect(of([before, after(), objection, baseless]).changes[0]?.disputes).toHaveLength(1);
    const unread = { ...objection, record: { superseded_by: [noteLoc('other.md', D, 3)] } };
    expect(of([before, after(), unread]).changes[0]?.disputes).toHaveLength(1);
    const over = {
      ...objection,
      text: text(
        `[contradiction] @effective[2026-01-10,2026-02-01) Red fades ${at(A)}`,
        '2026-01-10',
      ),
    };
    expect(of([before, after(), over]).changes[0]?.disputes).toEqual([]);
  });

  it('keeps the objections to a replacement that is withheld', () => {
    const objection = { id: C, text: text(`[contradiction] No ${at(B)}`, '2026-02-10') };
    const [item] = of([before, after('#inferred'), objection]).withheld;
    expect(item?.disputes.map((d) => [d.against, ...ids([d.entry])])).toEqual([['after', C]]);
  });

  it('finds an objection by the line the server resolved when the name says nothing here', () => {
    const objection = {
      id: C,
      text: text(`[contradiction] No ${at(A, 'Old name')}`, '2026-01-10'),
    };
    expect(of([before, after(), objection]).changes[0]?.disputes).toHaveLength(1);
    const reads = made({ 'yard.md': [before, after(), objection] });
    const pointer = reads[0]?.lines?.[2]?.pointers[0];
    if (!pointer) throw new Error('no pointer');
    pointer.resolved = false;
    expect(reflect({ reads, today: TODAY }).changes[0]?.disputes).toEqual([]);
  });

  it('takes the whole list of replacements of a line the server cut', () => {
    const [read] = made({ 'yard.md': [before, after()] });
    const line = read?.lines?.[0];
    if (!read || !line) throw new Error('no line');
    const by = line.superseded_by ?? [];
    delete line.superseded_by;
    line.cut = true;
    const cut: ReadResult = { ...read, superseded: [{ line: 3, by }] };
    const { changes } = reflect({ reads: [cut], today: TODAY });
    expect(changes).toHaveLength(1);
    expect(changes[0]?.before.shortened).toBe(true);
    expect(reflect({ reads: [cut], today: TODAY }).incomplete).toEqual(['team/yard/yard.md']);
  });
});

describe('predictions', () => {
  const said = '2026-03-01';
  const prediction = {
    id: A,
    text: text('[prediction] @effective[2026-06-01,2026-07-01) It rains in June', said),
  };
  const outcome = (body: string, day = '2026-07-02', id = B): Made => ({
    id,
    text: text(`[outcome] ${body}, for ${at(A)}`, day),
  });

  it('reads a verdict only from the start of the line', () => {
    const verdict = (body: string) => verdictOf(`- [outcome] ${body} #stated`);
    expect(verdict('Fulfilled: it rained')).toBe('fulfilled');
    expect(verdict('partially fulfilled: it drizzled')).toBe('partly');
    expect(verdict('not fulfilled: dry')).toBe('not');
    expect(verdict('unclear: nobody looked')).toBe('unclear');
    expect(verdict('Nobody says it was fulfilled: dry')).toBeNull();
    expect(verdict('fulfilled in part')).toBeNull();
    expect(verdict('constructor: x')).toBeNull();
    expect(verdictOf(undefined)).toBeNull();
  });

  it('gives no verdict of its own', () => {
    expect(of([prediction, outcome('It rained on nine days')]).predictions).toMatchObject([
      { result: null },
    ]);
  });

  it('says that outcomes disagree', () => {
    const two = [
      prediction,
      outcome('fulfilled: rain'),
      outcome('not fulfilled: dry', '2026-07-03', C),
    ];
    expect(of(two).predictions).toMatchObject([{ result: 'disagree', outcomes: [{}, {}] }]);
  });

  it('credits a measurement and its correction only from each recording day', () => {
    const retry = {
      id: A,
      text: text('[prediction] Retry adds a line operation=note_append', said),
    };
    const result = {
      id: B,
      text: text(
        `[outcome] fulfilled: two lines operation=note_append for ${at(A)}`,
        '2026-07-01',
        '#stated',
        '2026-07-05',
      ),
    };
    const fix = {
      id: C,
      text: text(
        `[supersedes] not fulfilled: one line operation=note_append replaces ${at(B)}`,
        '2026-07-02',
        '#stated',
        '2026-07-10',
      ),
    };
    const on = (day: string) => of([retry, result, fix], day);
    expect(on('2026-07-04').open[0]?.aside).toMatchObject([{ why: 'recorded-later' }]);
    expect(on('2026-07-05').predictions[0]?.result).toBe('fulfilled');
    expect(on('2026-07-09').predictions[0]?.result).toBe('fulfilled');
    expect(on('2026-07-10').predictions[0]?.result).toBe('not');
  });

  it('does not guess a recording day from an observation or a partial date', () => {
    const result = outcome('fulfilled: rain');
    for (const stamp of ['', '(by:ada 2026-07)', '(by:ada 2026)']) {
      const line = { ...result, text: result.text.replace('(by:ada 2026-07-02)', stamp) };
      expect(of([prediction, line], '2026-07-15').open[0]?.aside).toMatchObject([
        { why: 'recording-unknown' },
      ]);
    }
  });

  it('uses the recorded correction even if an earlier stamp is missing or imprecise', () => {
    const forecast = { id: A, text: text('[prediction] Retry operation=note_append', said) };
    const result = outcome('fulfilled: operation=file_create');
    const fix = (id: string, previous: string) => ({
      id,
      text: text(
        `[supersedes] not fulfilled: operation=note_append replaces ${at(previous)}`,
        '2026-07-10',
      ),
    });
    for (const stamp of ['', '(by:ada 2026-10)']) {
      const line = { ...result, text: result.text.replace('(by:ada 2026-07-02)', stamp) };
      expect(of([forecast, line, fix(C, B)]).predictions[0]?.result).toBe('not');
      const middle = {
        id: C,
        text: `[supersedes] replaces ${at(B)} #stated ${stamp} src:[[Log]] (2026-07-03)`,
      };
      expect(of([forecast, result, middle, fix(D, C)]).predictions[0]?.result).toBe('not');
    }
  });

  it('cannot assume an unread or shortened prediction had no conditions', () => {
    const result = outcome('fulfilled: rain');
    const cut: Made = { ...prediction, record: { cut: true } };
    expect(of([cut, result]).open[0]?.aside).toMatchObject([{ why: 'conditions-unknown' }]);
    const cutResult: Made = { ...result, record: { cut: true } };
    expect(of([prediction, cutResult]).predictions[0]?.result).toBeNull();
    const reads = made({ 'yard.md': [prediction], 'results.md': [result] });
    const unread = reads.map((r, i) => (i === 0 ? { ...r, text: '' } : r));
    expect(reflect({ reads: unread, today: TODAY }).open[0]?.aside).toMatchObject([
      { why: 'conditions-unknown' },
    ]);
  });

  it('does not use ambiguous or shortened measurements as matches', () => {
    const forecast = { id: A, text: text('[prediction] Retry operation=note_append', said) };
    const match = outcome('fulfilled: operation=note_append');
    for (const line of [
      outcome('fulfilled: operation=note_append operation=file_create'),
      outcome('fulfilled: operation=unknown'),
      { ...match, record: { cut: true } },
    ]) {
      expect(of([forecast, line]).open[0]?.aside).toMatchObject([{ why: 'conditions-unknown' }]);
    }
    expect(of([prediction, match]).open[0]?.aside).toMatchObject([{ why: 'conditions-unknown' }]);
  });

  it('does not use a copied line id in a partial read to guess the measured note', () => {
    const forecast = { id: A, text: text('[prediction] Retry operation=note_append', said) };
    const [copy, report] = made({
      'copy.md': [forecast],
      'report.md': [outcome('fulfilled: operation=note_append')],
    });
    if (!copy || !report) throw new Error('no notes');
    const partial = {
      ...copy,
      loc: { ...copy.loc, lines: [3, 3] } as ReadResult['loc'],
      text: copy.text.split('\n').slice(2).join('\n'),
    };
    const result = reflect({ reads: [partial, report], today: TODAY });
    expect(result.open[0]?.why).toBe('no-outcome');
    expect(ids(result.unlinked)).toEqual([B]);
  });

  it('counts a corrected outcome and not the one it replaced', () => {
    const fixed = {
      id: C,
      text: text(`[supersedes] not fulfilled: wrong gauge, replaces ${at(B)}`, '2026-07-09'),
    };
    const [card] = of([prediction, outcome('fulfilled: rain'), fixed]).predictions;
    expect(card?.result).toBe('not');
    expect(ids(card?.outcomes.map((o) => o.entry) ?? [])).toEqual([C]);
    expect(card?.unread).toBe(false);
    const by = [noteLoc('yard.md', C, 5), noteLoc('other.md', D, 3)];
    const partly = { ...outcome('fulfilled: rain'), record: { superseded_by: by } };
    expect(of([prediction, partly, fixed]).predictions).toMatchObject([
      { result: 'not', unread: true },
    ]);
    // Until the correction starts, the first outcome stands.
    const later = {
      id: C,
      text: text(
        `[supersedes] @effective:2027-01-01 not fulfilled: x, replaces ${at(B)}`,
        '2026-07-09',
      ),
    };
    expect(of([prediction, outcome('fulfilled: rain'), later]).predictions[0]?.result).toBe(
      'fulfilled',
    );
  });

  it('leaves out a correction still to come when another one stands', () => {
    const fix = (id: string, verdict: string, day: string) => ({
      id,
      text: text(`[supersedes] @effective:${day} ${verdict}: x, replaces ${at(B)}`, '2026-07-09'),
    });
    const now = fix(C, 'not fulfilled', '2026-07-09');
    const later = fix(D, 'unclear', '2027-01-01');
    const [card] = of([prediction, outcome('fulfilled: rain'), now, later]).predictions;
    expect(card).toMatchObject({ result: 'not', outcomes: [{}], aside: [] });
  });

  it('knows no outcome once an inference replaced the recorded one', () => {
    const guess = {
      id: C,
      text: text(`[supersedes] not fulfilled: x, replaces ${at(B)}`, '2026-07-09', '#inferred'),
      by: 'agent:scout',
    };
    const result = of([prediction, outcome('fulfilled: rain'), guess]);
    expect(result.predictions).toEqual([]);
    expect(result.open).toMatchObject([{ why: 'none-qualifies', aside: [{ why: 'not-stated' }] }]);
  });

  it('knows no outcome when the line that replaced it was not read', () => {
    const replaced = {
      ...outcome('fulfilled: rain'),
      record: { superseded_by: [noteLoc('other.md', C, 3)] },
    };
    expect(of([prediction, replaced]).open).toMatchObject([
      { why: 'none-qualifies', aside: [{ why: 'replaced' }] },
    ]);
  });

  it('says that a correction was not read, on whatever branch and card it is missing', () => {
    const unreadBy = (...locs: NoteLoc[]) => ({
      ...outcome('fulfilled: rain'),
      record: { superseded_by: locs },
    });
    const [here, there] = [noteLoc('yard.md', C, 5), noteLoc('other.md', D, 3)];
    const guess = {
      id: C,
      text: text(`[supersedes] not fulfilled: x, replaces ${at(B)}`, '2026-07-05', '#inferred'),
    };
    expect(of([prediction, unreadBy(here, there), guess]).open).toMatchObject([{ unread: true }]);
    expect(of([prediction, unreadBy(here), guess]).open).toMatchObject([{ unread: false }]);
    const second = { ...outcome('fulfilled: rain'), id: 'eeeeeeeeeeee' };
    expect(of([prediction, unreadBy(here, there), guess, second]).predictions).toMatchObject([
      { result: 'fulfilled', unread: true },
    ]);
    // One of two corrections was replaced in turn, by a line that was not read.
    const fix = (id: string, verdict: string): Made => ({
      id,
      text: text(`[supersedes] ${verdict}: x, replaces ${at(B)}`, '2026-07-05'),
    });
    const lost = { ...fix(D, 'unclear'), record: { superseded_by: [there] } };
    const twice = [prediction, outcome('fulfilled: rain'), fix(C, 'not fulfilled'), lost];
    expect(of(twice).predictions).toMatchObject([{ result: 'not', unread: true }]);
  });

  it('keeps an outcome that does not count beside one that does', () => {
    const guess = {
      id: C,
      text: text(`[outcome] not fulfilled: x, for ${at(A)}`, '2026-07-02', '#hunch'),
    };
    const [card] = of([prediction, outcome('fulfilled: rain'), guess]).predictions;
    expect(card).toMatchObject({ result: 'fulfilled', aside: [{ why: 'not-stated' }] });
  });

  it('holds the dates against each other', () => {
    const why = (day: string) => of([prediction, outcome('fulfilled: x', day)]);
    expect(why('2026-02-01').open[0]?.aside).toMatchObject([{ why: 'before' }]);
    expect(why('2027-02-01').open[0]?.aside).toMatchObject([{ why: 'future' }]);
    const flags = (day: string) => {
      const [first] = why(day).predictions[0]?.outcomes ?? [];
      return first && [first.early, first.orderUnclear];
    };
    expect(flags('2026-03-01')).toEqual([true, true]);
    expect(flags('2026-03')).toEqual([true, true]);
    expect(flags('2026-06-29')).toEqual([true, false]);
    // The period ends before 1 July: its last day is 30 June.
    expect(flags('2026-06-30')).toEqual([false, false]);
  });

  it('says that a prediction was written down after its outcome', () => {
    const late = {
      id: A,
      text: text('[prediction] It rains in June', said, '#stated', '2026-08-01'),
    };
    const [card] = of([late, outcome('fulfilled: rain')]).predictions;
    expect(card).toMatchObject({ period: 'none', outcomes: [{ hindsight: true }] });
  });

  it('holds no outcome against a prediction without a date', () => {
    const undated = { id: A, text: '[prediction] It rains in June #stated src:[[Log]]' };
    const result = of([undated, outcome('fulfilled: rain')]);
    expect(result.predictions).toEqual([]);
    expect(result.open).toMatchObject([{ why: 'undated', aside: [{ why: 'no-order' }] }]);
  });

  it('does not take the replacement of a prediction for its outcome', () => {
    const revised = {
      id: B,
      text: text(`[supersedes] It rains in July, replaces ${at(A)}`, '2026-04-01'),
    };
    const result = of([prediction, revised]);
    expect(result.predictions).toEqual([]);
    expect(ids(result.open.map((o) => o.prediction))).toEqual([A]);
    expect(result.changes).toHaveLength(1);
    // An outcome that names the revised prediction is held against that one.
    const told = { id: C, text: text(`[outcome] fulfilled: rain, for ${at(B)}`, '2026-07-30') };
    const both = of([prediction, revised, told]);
    expect(ids(both.predictions.map((p) => p.prediction))).toEqual([B]);
    expect(ids(both.open.map((o) => o.prediction))).toEqual([A]);
  });

  it('lists an outcome that names no prediction read', () => {
    const lost = { id: B, text: text(`[outcome] fulfilled: x, for ${at(D)}`, '2026-07-02') };
    const fact = { id: C, text: text('[fact] It rained', '2026-07-02') };
    const onFact = { id: D, text: text(`[outcome] fulfilled: x, for ${at(C)}`, '2026-07-02') };
    expect(ids(of([prediction, lost]).unlinked)).toEqual([B]);
    expect(ids(of([fact, onFact]).unlinked)).toEqual([D]);
  });

  it('shows objections to the prediction, the outcome and an outcome since corrected', () => {
    const lines = (target: string) => [
      prediction,
      outcome('fulfilled: rain'),
      { id: C, text: text(`[supersedes] not fulfilled: dry, replaces ${at(B)}`, '2026-07-09') },
      { id: D, text: text(`[contradiction] No ${at(target)}`, '2026-07-10') },
    ];
    const sides = (target: string) =>
      of(lines(target)).predictions[0]?.disputes.map((d) => d.against);
    expect(sides(A)).toEqual(['prediction']);
    // The card shows the correction: an objection to what it replaced is not one to it.
    expect(sides(B)).toEqual(['earlier-outcome']);
    expect(sides(C)).toEqual(['outcome']);
    expect(sides(`${C}]] [[yard#^${A}`)).toEqual(['prediction', 'outcome']);
    expect(sides(`${B}]] [[yard#^${C}`)).toEqual(['earlier-outcome', 'outcome']);
  });

  it('dates an outcome whose text was not read by when it holds', () => {
    const fixed = {
      id: C,
      text: `[supersedes] @effective:2026-07-09 not fulfilled: x, replaces ${at(B)} #stated src:[[Log]]`,
    };
    const reads = made({ 'other.md': [fixed], 'yard.md': [prediction, outcome('fulfilled: x')] });
    const unread = reads.map((r, i) => (i === 0 ? { ...r, text: '' } : r));
    expect(
      ids(
        reflect({ reads: unread, today: TODAY }).predictions[0]?.outcomes.map((o) => o.entry) ?? [],
      ),
    ).toEqual([C]);
  });
});

describe('what was read', () => {
  const one = { id: A, text: text('[prediction] It rains', '2026-03-01') };
  const told = (title: string) => ({
    id: B,
    text: text(`[outcome] fulfilled: x, for ${at(A, title)}`, '2026-07-02'),
  });

  it('follows a name as the server does: path, title and file name, in the same vault', () => {
    const count = (name: string) =>
      reflect({
        reads: made({ 'plans/rain.md': [one], 'yard.md': [told(name)] }),
        today: TODAY,
      }).predictions.length;
    expect(['plans/rain.md', 'plans/rain', 'rain', 'snow'].map(count)).toEqual([1, 1, 1, 0]);
    const reads = made({ 'plans/rain.md': [one], 'yard.md': [told('rain')] });
    for (const line of [reads[0], ...(reads[0]?.lines ?? [])]) {
      if (line && 'note' in line.loc) line.loc.vault = 'org';
    }
    expect(reflect({ reads, today: TODAY }).predictions).toEqual([]);
  });

  it('joins the spans of a note, and says when part of it was not read', () => {
    const [whole] = made({ 'yard.md': [one, told('yard')] });
    if (!whole?.lines) throw new Error('no note');
    const all = whole.text.split('\n');
    const checksum = `sha256:${'a'.repeat(64)}`;
    const span = (first: number, last: number, truncated: boolean): ReadResult => ({
      loc: { vault: VAULT, note: 'yard.md', checksum, lines: [first, last] },
      text: `${all.slice(first - 1, last).join('\n')}\n`,
      truncated,
      lines: (whole.lines ?? []).filter((l) => {
        const n = l.loc.lines?.[0] ?? 0;
        return n >= first && n <= last;
      }),
    });
    const run = (...reads: ReadResult[]) => {
      const { predictions, incomplete } = reflect({ reads, today: TODAY });
      return [predictions.length, incomplete];
    };
    expect(run(span(4, 4, false), span(1, 3, true))).toEqual([1, []]);
    expect(run(span(1, 3, true))).toEqual([0, ['team/yard/yard.md']]);
    expect(run(span(1, 2, true), span(4, 4, false))).toEqual([0, ['team/yard/yard.md']]);
    // The title is on a line that was not read: the line id still finds the prediction.
    const named = made({ 'plans/rain.md': [one, told('The rain')] });
    const [part] = named;
    if (!part?.lines) throw new Error('no note');
    const loc = { ...part.loc, lines: [3, 4] } as ReadResult['loc'];
    const tail = { ...part, loc, text: part.text.split('\n').slice(2).join('\n') };
    expect(run(tail)).toEqual([1, ['team/yard/plans/rain.md']]);
    expect(run({ ...whole, cut: true })).toEqual([1, ['team/yard/yard.md']]);
    const other = span(4, 4, false);
    if ('note' in other.loc) other.loc.checksum = `sha256:${'b'.repeat(64)}`;
    expect(run(span(1, 3, true), other)).toEqual([1, ['team/yard/yard.md']]);
  });

  it('gives the same answer whatever the order of the reads, and changes none of them', () => {
    const before = structuredClone(ORCHARD_READS);
    const keys = (reads: readonly ReadResult[]) => {
      const { changes, predictions, open, withheld } = reflect({ reads, today: ORCHARD_TODAY });
      return [changes, predictions, open, withheld].map((cards) =>
        cards.map((c: { key: string }) => c.key),
      );
    };
    expect(keys([...ORCHARD_READS].reverse())).toEqual(keys(ORCHARD_READS));
    expect(ORCHARD_READS).toEqual(before);
  });

  it('answers nothing for nothing', () => {
    expect(reflect({ reads: [], today: TODAY })).toEqual({
      today: TODAY,
      changes: [],
      predictions: [],
      open: [],
      withheld: [],
      unlinked: [],
      incomplete: [],
    });
  });
});
