import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  all,
  HARBOR,
  handoff,
  line,
  link,
  note,
  NOW,
  OPTIONS,
  pointer,
  replacedBy,
  typed,
  VAULT,
} from './fixture';
import { milestonesOf } from './milestones';
import type { History, Kind, NoteRecord, Options } from './types';

const PRIVATE = 'person/bob';

function history(notes: NoteRecord[], extra: Partial<History> = {}): History {
  return { scope: { vault: VAULT, folder: null }, notes: all(...notes), ...extra };
}

function of(kind: Kind, from: History, options: Partial<Options> = {}) {
  // Of the years and sizes, the highest: it comes last.
  const { milestones } = milestonesOf(from, { ...OPTIONS, ...options });
  return milestones.findLast((m) => m.kind === kind);
}

const NO_HANDOFFS = 'Handoffs between agents were not looked at.';

describe('the example project', () => {
  it('gives dated records, oldest first, each with its lines and its bounds', () => {
    const { milestones, limits } = milestonesOf(HARBOR, OPTIONS);
    expect(milestones.map((m) => [m.id, m.day])).toEqual([
      ['years:1', '2024-03-06'],
      ['conflict', '2025-02-12'],
      ['years:2', '2025-03-06'],
      ['years:3', '2026-03-06'],
      ['connection', '2026-06-01'],
      ['handoff', '2026-06-01'],
    ]);
    expect(limits).toEqual([]);
    for (const m of milestones) {
      expect(m.evidence.length).toBeGreaterThan(0);
      expect(m.bounds).toContain('earlier ones may have existed');
    }
    // Plain data: what is kept or compared is the same thing.
    expect(JSON.parse(JSON.stringify(milestones))).toEqual(milestones);
  });

  it('says "on record", and never first ever', () => {
    const words = JSON.stringify(milestonesOf(HARBOR, { ...OPTIONS, sizes: [1] }));
    expect(words).toContain('First verified handoff on record');
    expect(words).not.toMatch(/first[- ]ever|very first|never before|streak|score|rank/i);
  });

  it('does not depend on the order or the number of times a record came', () => {
    const { notes, links, handoffs } = HARBOR;
    const twice = <T>(records: readonly T[]) => all(...[...records, ...records].reverse());
    const again: History = {
      ...HARBOR,
      notes: twice(notes.records.map((n) => ({ ...n, lines: [...n.lines, ...n.lines].reverse() }))),
      links: twice(links?.records ?? []),
      handoffs: twice(handoffs?.records ?? []),
    };
    const options = { ...OPTIONS, sizes: [1, 2, 3, 4, 5, 6] };
    expect(milestonesOf(again, options)).toEqual(milestonesOf(HARBOR, options));
    expect(of('size', again, options)?.level).toBe(3);
  });
});

describe('first verified handoff', () => {
  const receiver = note('b.md', [line('b', '2026-06-01', { by: 'juno' })]);
  const notes = [note('a.md', [line('a', '2026-05-01', { by: 'scout' })]), receiver];
  const one = (extra = {}, at = '2026-06-01T10:00:00Z') =>
    of(
      'handoff',
      history(notes, { handoffs: all(handoff(['a.md', 'a'], ['b.md', 'b'], at, extra)) }),
    );

  it('takes a citation and a later act, and not a read', () => {
    expect(one()?.explanation).toBe(
      'scout wrote a line, and juno cited it in a line of their own.',
    );
    expect(one({ evidence: 'action' })?.day).toBe('2026-06-01');
    expect(one({ evidence: 'read' })).toBeUndefined();
  });

  it('leaves out self-use, the future, and a use before the line was written', () => {
    expect(one({ from: 'agent:juno' })).toBeUndefined();
    const act = { evidence: 'action' };
    // Each fits the hour within a day, but the source is the younger of the two.
    const late = note('a.md', [line('a', '2026-06-02', { by: 'scout' })]);
    const early = note('b.md', [line('b', '2026-05-31', { by: 'juno' })]);
    const cited = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T10:00:00Z');
    expect(of('handoff', history([late, early], { handoffs: all(cited) }))).toBeUndefined();
    expect(one(act, '2026-12-25T09:00:00Z')).toBeDefined();
    expect(one(act, '2026-12-25T09:00:01Z')).toBeUndefined();
    const older = note('b.md', [line('b', '2026-04-01', { by: 'juno' })]);
    const before = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-04-15T10:00:00Z', {
      evidence: 'action',
    });
    const source = note('a.md', [line('a', '2026-05-01', { by: 'scout' })]);
    expect(of('handoff', history([source, older], { handoffs: all(before) }))).toBeUndefined();
    expect(one({}, '2026-04-29T23:59:59Z')).toBeUndefined();
    expect(one({}, 'yesterday')).toBeUndefined();
    const same = notes.map((n) => ({
      ...n,
      lines: n.lines.map((l) => ({ ...l, author: { ...l.author, actor: 'agent:juno' } })),
    }));
    const record = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T10:00:00Z', {
      from: 'agent:juno',
    });
    expect(of('handoff', history(same, { handoffs: all(record) }))).toBeUndefined();
  });

  it('must fit what its lines say: who wrote them, and when', () => {
    expect(one({ from: 'agent:robin', to: 'agent:finch' })).toBeUndefined();
    expect(one({ from: 'agent:robin' })).toBeUndefined();
    expect(one({ to: 'agent:finch' })).toBeUndefined();
    // A citation is made by writing the line; a later act can name an older one.
    expect(one({}, '2026-05-30T10:00:00Z')).toBeUndefined();
    expect(one({}, '2026-05-31T10:00:00Z')).toBeDefined();
    expect(one({}, '2026-06-02T10:00:00Z')).toBeDefined();
    expect(one({}, '2026-06-03T10:00:00Z')).toBeUndefined();
    // The stamp is a day somewhere between 12 hours behind UTC and 14 ahead of it.
    expect(one({}, '2026-05-31T09:59:59Z')).toBeUndefined();
    expect(one({}, '2026-06-02T11:59:59Z')).toBeDefined();
    expect(one({}, '2026-06-02T12:00:00Z')).toBeUndefined();
    expect(one({ evidence: 'action' }, '2026-06-03T10:00:00Z')).toBeDefined();
    expect(one({ evidence: 'action' }, '2026-05-30T10:00:00Z')).toBeUndefined();
    const [source] = notes;
    const unnamed = note('b.md', [line('b', '2026-06-01', { by: 'unknown' })]);
    const record = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T10:00:00Z', {
      to: 'agent:unknown',
    });
    const from = history(source ? [source, unnamed] : [], { handoffs: all(record) });
    expect(of('handoff', from)).toBeUndefined();
  });

  it('takes the first of one day by the hour, not by the name of its note', () => {
    const morning = note('z.md', [line('z', '2026-05-01', { by: 'scout' })]);
    const records = all(
      handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T17:00:00Z'),
      handoff(['z.md', 'z'], ['b.md', 'b'], '2026-06-01T08:00:00Z'),
    );
    const from = history([...notes, morning], { handoffs: records });
    expect(of('handoff', from)?.evidence[0]?.note).toBe('z.md');
  });

  it('takes the earliest of several, by the instant and not by its text', () => {
    const at = (when: string) => handoff(['a.md', 'a'], ['b.md', 'b'], when);
    // 1 June 01:00 in Tokyo is 31 May in UTC.
    const several = all(at('2026-06-01T00:30:00Z'), at('2026-06-01T01:00:00+09:00'));
    expect(of('handoff', history(notes, { handoffs: several }))?.day).toBe('2026-05-31');
  });

  it('is the earliest found, or the first with a day, when another cannot be checked', () => {
    const good = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T10:00:00Z');
    const other = handoff(['c.md', 'c'], ['b.md', 'b'], '2026-05-31T10:00:00Z');
    const undated = note('c.md', [typed(line('c', '2026-01-01', { by: 'scout' }))]);
    const from = (more: NoteRecord[]) =>
      of('handoff', history([...notes, ...more], { handoffs: all(good, other) }));
    expect(from([])).toMatchObject({ day: '2026-06-01', complete: false });
    expect(from([undated])).toMatchObject({
      title: 'First verified handoff with a recorded day',
      complete: true,
    });
    // One an hour later could not have been first, whatever it lacks.
    const after = { ...other, at: '2026-06-01T11:00:00Z' };
    for (const more of [[], [undated]]) {
      const from = history([...notes, ...more], { handoffs: all(good, after) });
      expect(of('handoff', from)?.title).toBe('First verified handoff on record');
    }
  });

  it('needs both lines to be readable now, and says nothing of one that is not', () => {
    const theirs = [note('a.md', [line('a', '2026-05-01', { by: 'scout' })], PRIVATE), receiver];
    const record = handoff(['a.md', 'a'], ['b.md', 'b'], '2026-06-01T10:00:00Z', {
      source: { vault: PRIVATE, note: 'a.md', line: 'a' },
    });
    const from = history(theirs, { handoffs: all(record) });
    expect(of('handoff', from, { readable: [VAULT, PRIVATE] })?.day).toBe('2026-06-01');
    const report = milestonesOf(from, OPTIONS);
    expect(report.milestones).toEqual([]);
    expect(JSON.stringify(report)).not.toContain(PRIVATE);
  });
});

describe('first connection across distant periods', () => {
  const two = (far: string, near: string) => [
    note('old.md', [line('o', far)]),
    note('new.md', [line('n', near)]),
  ];
  const linked = (notes: NoteRecord[], to: [string, string?] = ['old.md', 'o']) =>
    of('connection', history(notes, { links: all(link(['new.md', 'n'], to)) }));

  it('needs 180 days between the two writes', () => {
    expect(linked(two('2026-01-01', '2026-06-30'))?.day).toBe('2026-06-30');
    expect(linked(two('2026-01-01', '2026-06-29'))).toBeUndefined();
  });

  it('is not made by an import: old subjects written down today are not old lines', () => {
    const near = note('new.md', [line('n', '2026-12-20')]);
    const imported = [
      note('old.md', [
        line('o', '2026-12-20', { date: '2019-03-01', valid: { from: '2019-03-01' } }),
      ]),
      near,
    ];
    expect(linked(imported)).toBeUndefined();
    // The same archive copied in as files, with its old stamps typed on it.
    const copied = [note('old.md', [typed(line('o', '2019-03-01'))]), near];
    expect(linked(copied)).toBeUndefined();
    const report = milestonesOf(
      history(copied, { links: all(link(['new.md', 'n'], ['old.md', 'o'])) }),
      OPTIONS,
    );
    expect(report.limits.join(' ')).toMatch(/1 line has no server record.*Some links/);
  });

  it('is not made by a line about something older that was brought in later', () => {
    const old = note('old.md', [line('o', '2026-01-01')]);
    const near = (date: string) => note('new.md', [line('n', '2026-12-01', { date })]);
    expect(linked([old, near('2026-11-01')])).toBeUndefined();
    expect(linked([old, near('2026-11-02')])).toBeDefined();
    // An archive that was brought in long ago has been here since.
    const archive = note('old.md', [line('o', '2026-01-01', { date: '2019-01-01' })]);
    expect(linked([archive, near('2026-12-01')])).toBeDefined();
  });

  it('dates a link to a whole note by the last line written there before it', () => {
    const near = note('new.md', [line('n', '2026-12-01')]);
    expect(linked(two('2026-01-01', '2026-12-01'), ['old.md'])?.evidence[1]?.line).toBe('o');
    const busy = [note('old.md', [line('o', '2026-01-01'), line('p', '2026-11-01')]), near];
    expect(linked(busy, ['old.md'])).toBeUndefined();
    const since = [note('old.md', [line('o', '2026-01-01'), line('p', '2026-12-10')]), near];
    expect(linked(since, ['old.md'])?.day).toBe('2026-12-01');
    // Nothing was there yet: no link to an earlier line, and no missing record either.
    const later = [note('old.md', [line('p', '2026-12-10')]), near];
    const whole = history(later, { links: all(link(['new.md', 'n'], ['old.md'])) });
    expect(milestonesOf(whole, OPTIONS)).toEqual({ milestones: [], limits: [NO_HANDOFFS] });
    // A typed line may be the last one before the link, so nobody can tell.
    const typedIn = [
      note('old.md', [line('o', '2026-01-01'), typed(line('p', '2026-11-01'))]),
      near,
    ];
    expect(linked(typedIn, ['old.md'])).toBeUndefined();
  });

  it('is the same whichever of two links to one line was read first', () => {
    const [line, whole] = [
      link(['new.md', 'n'], ['old.md', 'o']),
      link(['new.md', 'n'], ['old.md']),
    ];
    const from = (...links: ReturnType<typeof link>[]) =>
      of('connection', history(two('2026-01-01', '2026-12-01'), { links: all(...links) }));
    expect(from(whole, line)).toEqual(from(line, whole));
    expect(from(whole, line)?.explanation).toContain('links to a line in another note');
  });

  it('says of a link to a whole note that its last line gives the day', () => {
    const near = note('new.md', [line('n', '2026-12-01')]);
    const old = note('old.md', [line('o', '2026-01-01')]);
    expect(linked([old, near], ['old.md'])?.explanation).toContain(
      'links to another note, whose last line before then was written down on 2026-01-01',
    );
    expect(linked([old, near])?.explanation).toContain('links to a line in another note');
  });

  it('is only the earliest found while a note it could rest on was not read', () => {
    const ends = [...two('2026-01-01', '2026-12-01'), note('late.md', [line('l', '2026-12-02')])];
    const links = (...more: ReturnType<typeof link>[]) =>
      of(
        'connection',
        history(ends, { links: all(link(['new.md', 'n'], ['old.md', 'o']), ...more) }),
      );
    expect(links(link(['new.md', 'n'], ['far.md', 'f']))).toMatchObject({ complete: false });
    // A source holds no line of this memory, and a vault out of reach is not mentioned.
    expect(links(link(['new.md', 'n'], ['sources/call.md'], { name: 'src' }))?.title).toBe(
      'First connection across distant periods on record',
    );
    const theirs = link(['new.md', 'n'], ['far.md', 'f'], { vault: PRIVATE });
    expect(links(theirs)?.title).toBe('First connection across distant periods on record');
    expect(links(link(['lost.md', 'n'], ['old.md', 'o']))?.complete).toBe(false);
    // A line that is gone links nothing, and a later link was not first.
    expect(links(link(['new.md', 'gone'], ['old.md', 'o']))?.title).toContain('on record');
    expect(links(link(['late.md', 'l'], ['far.md', 'f']))?.complete).toBe(true);
    // A line under Relations carries no stamp.
    for (const far of ['old.md', 'far.md']) {
      expect(links(link(['new.md'], [far]))).toMatchObject({
        title: 'First connection across distant periods with a recorded day',
        complete: true,
      });
    }
  });

  it('is between two notes, and needs the far one to be readable', () => {
    const own = [note('new.md', [line('o', '2026-01-01'), line('n', '2026-12-01')])];
    expect(linked(own, ['new.md', 'o'])).toBeUndefined();
    const theirs = [
      note('old.md', [line('o', '2026-01-01')], PRIVATE),
      note('new.md', [line('n', '2026-12-01')]),
    ];
    const from = history(theirs, {
      links: all(link(['new.md', 'n'], ['old.md', 'o'], { vault: PRIVATE })),
    });
    expect(of('connection', from, { readable: [VAULT, PRIVATE] })).toBeDefined();
    expect(milestonesOf(from, OPTIONS).milestones).toEqual([]);
    expect(milestonesOf(from, OPTIONS).limits.join(' ')).not.toContain('Some links');
  });
});

describe('first resolved conflict', () => {
  const claim = (extra = {}) => line('c', '2026-01-05', extra);
  const objection = (extra = {}, day = '2026-02-05') =>
    line('x', day, {
      category: 'contradiction',
      pointers: [pointer('contradicts', 'n', 'c')],
      ...extra,
    });
  const end = (extra = {}) => line('s', '2026-03-05', { category: 'supersedes', ...extra });
  const by = (id: string) => replacedBy('n.md', id);
  const against = all(link(['n.md', 'x'], ['n.md', 'c'], { name: 'contradicts' }));
  const whole = (...lines: ReturnType<typeof line>[]) =>
    history([note('n.md', lines)], { links: against });
  const conflict = (...lines: ReturnType<typeof line>[]) => of('conflict', whole(...lines));

  it('is settled by one stated line that replaced both sides', () => {
    expect(conflict(claim(by('s')), objection(by('s')), end())).toMatchObject({
      day: '2026-03-05',
      evidence: [{ line: 'c' }, { line: 'x' }, { line: 's' }],
    });
  });

  it('stays open while only one side was replaced, or only by a guess or a later change', () => {
    expect(conflict(claim(), objection(by('s')), end())).toBeUndefined();
    expect(conflict(claim(by('s')), objection(), end())).toBeUndefined();
    const guess = end({ provenance: 'inferred' });
    expect(conflict(claim(by('s')), objection(by('s')), guess)).toBeUndefined();
    const planned = end({ valid: { from: '2027-02-01' } });
    expect(conflict(claim(by('s')), objection(by('s')), planned)).toBeUndefined();
  });

  it('follows one correction to the next, and ends on the day the last one took effect', () => {
    const step = line('m', '2026-02-20', by('s'));
    const settled = conflict(
      claim(by('m')),
      objection(by('s')),
      step,
      end({ valid: { from: '2026-04-01' } }),
    );
    expect(settled?.day).toBe('2026-04-01');
    // Two lines that replace each other end the search, not the page.
    const loop = [line('m', '2026-02-20', by('q')), line('q', '2026-02-21', by('m'))];
    expect(conflict(claim(by('m')), objection(), ...loop)).toBeUndefined();
  });

  it('takes the earlier of two ways to the same line, whichever is found first', () => {
    const [slow, fast] = [
      line('m', '2026-03-01', { ...by('s'), valid: { from: '2026-10-01' } }),
      line('q', '2026-03-02', by('s')),
    ];
    const both = { superseded_by: [...by('m').superseded_by, ...by('q').superseded_by] };
    const back = { superseded_by: [...both.superseded_by].reverse() };
    for (const ways of [both, back]) {
      expect(conflict(claim(ways), objection(by('s')), slow, fast, end())?.day).toBe('2026-03-05');
    }
  });

  it('is not ended by a line that was replaced before it started, but by what replaced it', () => {
    const never = (extra: object) =>
      end({ valid: { from: '2026-06-01', to: '2026-04-01' }, ...by('t'), ...extra });
    const later = (extra: object) => line('t', '2026-04-01', { category: 'supersedes', ...extra });
    const sides = [claim(by('s')), objection(by('s'))];
    expect(conflict(...sides, never({}), later({ provenance: 'inferred' }))).toBeUndefined();
    expect(conflict(...sides, never({}), later({}))).toMatchObject({
      day: '2026-04-01',
      evidence: [{}, {}, { line: 't' }],
    });
    // One that held and ended since did settle it.
    const held = end({ valid: { from: '2026-03-05', to: '2026-04-01' }, ...by('t') });
    expect(conflict(...sides, held, later({ provenance: 'inferred' }))?.day).toBe('2026-03-05');
  });

  it('takes the line objected to from the link, not from the name written', () => {
    // Two notes hold the same line under the same name; the correction replaced one of them.
    const settled = replacedBy('d/h.md', 's');
    const here = note('d/h.md', [objection(settled), end()]);
    const twins = [note('n.md', [claim()]), note('d/n.md', [claim(settled)])];
    const to = (path: string) =>
      of(
        'conflict',
        history([here, ...twins], {
          links: all(link(['d/h.md', 'x'], [path, 'c'], { name: 'contradicts' })),
        }),
      );
    expect(to('n.md')).toBeUndefined();
    expect(to('d/n.md')?.evidence[0]?.note).toBe('d/n.md');
  });

  it('is not a first while an older one was settled on a day no record gives', () => {
    const lines = (day?: string) => [claim(by('s')), objection(by('s'), day), typed(end())];
    expect(conflict(...lines())).toBeUndefined();
    expect(milestonesOf(whole(...lines()), OPTIONS).limits.join(' ')).toContain(
      'settled by a line with no server record',
    );
    const links = all(...(HARBOR.links?.records ?? []), ...against.records);
    const beside = (day: string) =>
      of('conflict', {
        ...HARBOR,
        links,
        notes: all(...HARBOR.notes.records, note('n.md', lines(day))),
      });
    expect(beside('2025-01-05')).toMatchObject({
      title: 'First resolved conflict with a recorded day',
      complete: true,
    });
    expect(beside('2025-01-05')?.bounds).toContain('one of them may have come first');
    // Raised after the first was settled, it cannot have come before it.
    expect(beside('2025-02-13')?.title).toBe('First resolved conflict on record');
  });

  it('is dated by what settled it, also when a step before that has no recorded day', () => {
    const step = typed(line('m', '2026-02-20', by('s')));
    expect(conflict(claim(by('m')), objection(by('s')), step, end())).toMatchObject({
      title: 'First resolved conflict on record',
      day: '2026-03-05',
    });
  });

  it('keeps an undated settlement beside a dated one of the same dispute', () => {
    const ways = { superseded_by: [...by('s').superseded_by, ...by('t').superseded_by] };
    const [copied, stamped] = [typed(end()), line('t', '2026-06-01')];
    const sides = [claim(ways), objection(ways)];
    expect(conflict(...sides, copied, stamped)).toMatchObject({
      title: 'First resolved conflict with a recorded day',
      day: '2026-06-01',
    });
    // One that only replaced the dated one came after it.
    const settled = [claim(by('t')), objection(by('t')), line('t', '2026-06-01', by('s'))];
    expect(conflict(...settled, copied)?.title).toBe('First resolved conflict on record');
  });

  it('belongs to the folder its objection is in, wherever it was settled', () => {
    const settled = replacedBy('b/s.md', 's');
    const notes = all(
      note('a/x.md', [objection(settled)]),
      note('b/s.md', [end()]),
      note('c/n.md', [claim(settled)]),
    );
    const links = all(link(['a/x.md', 'x'], ['c/n.md', 'c'], { name: 'contradicts' }));
    const from = (folder: string) =>
      of('conflict', { scope: { vault: VAULT, folder }, notes, links });
    expect(from('a')?.day).toBe('2026-03-05');
    expect(from('b')).toBeUndefined();
    expect(from('c')).toBeUndefined();
  });

  it('is only the earliest found while a line that bears on an older one was not read', () => {
    const edge = link(['d/h.md', 'x'], ['far/n.md', 'c'], { name: 'contradicts' });
    const from = (links: ReturnType<typeof link>[], extra: object, day = '2025-01-05') => ({
      ...HARBOR,
      notes: all(...HARBOR.notes.records, note('d/h.md', [objection(extra, day), end()])),
      links: all(...(HARBOR.links?.records ?? []), ...links),
    });
    const settled = replacedBy('d/h.md', 's');
    // The line objected to, the link that says which it is, or the rest of a line cut short.
    for (const part of [from([edge], settled), from([], settled), from([edge], { cut: true })]) {
      expect(of('conflict', part)).toMatchObject({ complete: false });
      expect(milestonesOf(part, OPTIONS).limits.join(' ')).toContain('were not read');
    }
    const whole = from([edge], settled);
    const far = { ...whole, notes: all(...whole.notes.records, note('far/n.md', [claim()])) };
    expect(of('conflict', far)).toMatchObject({ complete: true });
    expect(of('conflict', from([edge], settled, '2025-02-13'))).toMatchObject({ complete: true });
  });

  it('says nothing of a side or a correction out of reach', () => {
    const from = (line: ReturnType<typeof objection>, vault: string) =>
      history([note('n.md', [line, end()])], {
        links: all({
          ...link(['n.md', 'x'], ['n.md', 'c'], { name: 'contradicts' }),
          to: { vault, note: 'n.md', line_id: 'c', checksum: '' },
        }),
      });
    const theirs = { superseded_by: by('s').superseded_by.map((l) => ({ ...l, vault: PRIVATE })) };
    const quiet = { milestones: [], limits: [NO_HANDOFFS] };
    expect(milestonesOf(from(objection(by('s')), PRIVATE), OPTIONS)).toEqual(quiet);
    expect(milestonesOf(from(objection(theirs), VAULT), OPTIONS)).toEqual(quiet);
    expect(milestonesOf(from(objection(by('s')), VAULT), OPTIONS)).not.toEqual(quiet);
  });

  it('is not taken as whole when a line outside the folder was cut short', () => {
    const scope = { vault: VAULT, folder: 'a' };
    const links = all(link(['a/x.md', 'x'], ['c/n.md', 'c'], { name: 'contradicts' }));
    const from = (extra: object) =>
      milestonesOf(
        {
          scope,
          links,
          notes: all(
            note('a/x.md', [objection(replacedBy('a/x.md', 's')), end()]),
            note('c/n.md', [claim(extra)]),
          ),
        },
        OPTIONS,
      ).limits.join(' ');
    expect(from({ cut: true })).toContain('were not read');
    expect(from({})).not.toContain('were not read');
  });
});

describe('years of history kept', () => {
  const kept = (...lines: ReturnType<typeof line>[]) => of('years', history([note('n.md', lines)]));

  it('counts whole years from the oldest line the server wrote down', () => {
    expect(kept(line('a', '2025-12-25'))).toMatchObject({ level: 1, day: '2026-12-25' });
    expect(kept(line('a', '2025-12-26'))).toBeUndefined();
    expect(kept(line('a', '2024-02-29'))).toMatchObject({ level: 2, day: '2026-03-01' });
  });

  it('is not made by an import or by a typed stamp', () => {
    expect(kept(line('a', '2026-12-01', { date: '2010-01-01' }))).toBeUndefined();
    expect(kept(typed(line('a', '2010-01-01')))).toBeUndefined();
    expect(kept(line('a', '2010'))).toBeUndefined();
  });

  it('takes nothing away for a gap', () => {
    const gap = kept(line('a', '2021-01-01'), line('b', '2026-12-01'));
    expect(gap?.level).toBe(5);
    expect(gap?.explanation).toContain('2 of the 6 calendar years');
  });
});

describe('size landmarks', () => {
  const notes = ['a', 'b', 'c'].map((n, i) =>
    note(`${n}.md`, [line(`${n}2`, '2026-12-01'), line(n, `2026-0${String(i + 1)}-01`)]),
  );

  it('are left out unless asked for, and give the day the note that made it came', () => {
    expect(of('size', history(notes))).toBeUndefined();
    expect(of('size', history(notes), { sizes: [2, 3, 5] })).toMatchObject({
      id: 'size:3',
      day: '2026-03-01',
    });
  });

  it('do not count older material brought in, or files with no server record', () => {
    const brought = [
      ...notes,
      note('d.md', [line('d', '2026-12-01', { date: '2026-11-01' })]),
      note('e.md', [typed(line('e', '2026-12-01'))]),
    ];
    expect(of('size', history(brought), { sizes: [3, 4, 5] })?.level).toBe(3);
    const fresh = note('f.md', [line('f', '2026-12-01', { date: '2026-11-02' })]);
    expect(of('size', history([...brought, fresh]), { sizes: [3, 4, 5] })?.level).toBe(4);
    const mixed = note('g.md', [
      line('old', '2026-01-01', { date: '2019-01-01' }),
      line('new', '2026-06-01'),
    ]);
    expect(of('size', history([mixed]), { sizes: [1] })).toMatchObject({
      day: '2026-06-01',
      evidence: [{ line: 'new', role: 'First new line of note 1' }],
    });
  });
});

describe('what was not read', () => {
  it('makes a first the earliest found so far', () => {
    const part = milestonesOf({ ...HARBOR, notes: { ...HARBOR.notes, complete: false } }, OPTIONS);
    expect(part.milestones.map((m) => m.complete)).toEqual(Array(6).fill(false));
    expect(part.milestones.map((m) => m.title).join()).not.toContain('First');
    expect(part.milestones[0]?.bounds).toContain('Not everything here was read');
  });

  it('is told feed by feed, with where a record begins', () => {
    const { handoffs, links } = HARBOR;
    const report = milestonesOf(
      {
        ...HARBOR,
        links: { records: links?.records ?? [], complete: false },
        handoffs: { ...all(...(handoffs?.records ?? [])), since: '2026-04-01' },
      },
      OPTIONS,
    );
    const partly = { records: handoffs?.records ?? [], complete: false };
    expect(of('handoff', { ...HARBOR, handoffs: partly })).toMatchObject({
      title: 'Earliest verified handoff found so far',
      complete: false,
    });
    const by = (kind: Kind) => report.milestones.find((m) => m.kind === kind);
    expect(by('connection')?.title).toBe('Earliest connection across distant periods found so far');
    expect(by('handoff')).toMatchObject({ complete: true });
    expect(by('handoff')?.bounds).toContain('reach back to 2026-04-01 and no further');
    expect(by('conflict')?.complete).toBe(false);
    expect(by('years')?.complete).toBe(true);
  });

  it('is said, and is not taken for nothing', () => {
    const { scope, notes } = HARBOR;
    expect(milestonesOf({ scope, notes }, OPTIONS).limits).toEqual([
      'Handoffs between agents were not looked at.',
      'Links between notes were not looked at, and connections and resolved conflicts are found through them.',
    ]);
    const cut = history([note('n.md', [line('a', '2024-01-01', { cut: true })])]);
    expect(of('years', cut)?.complete).toBe(false);
    // A line outside the folder does not make the folder's own history less whole.
    const outside = note('research/Other.md', [line('q', '2026-01-01', { cut: true })]);
    const near = {
      ...HARBOR,
      scope: { vault: VAULT, folder: 'decisions' },
      notes: all(...HARBOR.notes.records, outside),
    };
    expect(of('years', near)?.complete).toBe(true);
  });
});

describe('time and scope', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('gives the same report in every time zone', () => {
    const night = { ...OPTIONS, now: new Date('2026-12-31T23:30:00Z'), sizes: [1] };
    const report = milestonesOf(HARBOR, night);
    const days = ['Pacific/Kiritimati', 'Pacific/Pago_Pago'].map((zone) => {
      vi.stubEnv('TZ', zone);
      expect(milestonesOf(HARBOR, night)).toEqual(report);
      return night.now.getDate();
    });
    // The zones did change under it.
    expect(days).toEqual([1, 31]);
  });

  it('keeps the record of a line that is in its note twice, once typed', () => {
    const written = line('a', '2024-01-01');
    for (const lines of [
      [written, typed(written)],
      [typed(written), written],
    ]) {
      expect(of('years', history([note('n.md', lines)]))?.level).toBe(2);
    }
  });

  it('gives an older record its place when it is read later, under the same id', () => {
    const late = note('z.md', [line('z', '2020-01-01')]);
    const before = of('years', HARBOR);
    const after = of('years', { ...HARBOR, notes: all(...HARBOR.notes.records, late) });
    expect([before?.level, after?.level]).toEqual([3, 6]);
    const early = handoff(
      ['research/Tides.md', 't1'],
      ['ops/Desk.md', 'd'],
      '2026-05-25T00:00:00Z',
    );
    const handoffs = all(...(HARBOR.handoffs?.records ?? []), early);
    const desk = note('ops/Desk.md', [line('d', '2026-05-25', { by: 'juno' })]);
    const notes = all(...HARBOR.notes.records, desk);
    expect(of('handoff', { ...HARBOR, notes, handoffs })).toMatchObject({
      id: 'handoff',
      day: '2026-05-25',
    });
  });

  it('takes a stamp of tomorrow, from a server further east, and none after it', () => {
    const at = (day: string) =>
      of('size', history([note('n.md', [line('a', day)])]), { sizes: [1], now: NOW })?.day;
    expect(at('2026-12-26')).toBe('2026-12-26');
    expect(at('2026-12-27')).toBeUndefined();
  });

  it('keeps to a folder, and dates its links from the notes outside', () => {
    const scope = { vault: VAULT, folder: 'decisions' };
    const ids = milestonesOf({ ...HARBOR, scope }, OPTIONS).milestones.map((m) => m.id);
    expect(ids).toEqual(['years:1', 'conflict', 'years:2', 'years:3', 'connection', 'handoff']);
    const research = { vault: VAULT, folder: 'research' };
    expect(milestonesOf({ ...HARBOR, scope: research }, OPTIONS).milestones).toEqual([]);
  });

  it('holds nothing of a vault the viewer no longer reads', () => {
    expect(milestonesOf(HARBOR, { ...OPTIONS, readable: [] })).toEqual({
      milestones: [],
      limits: [],
    });
  });
});
