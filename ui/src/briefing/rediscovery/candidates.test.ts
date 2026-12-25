import { describe, expect, it } from 'vitest';

import { loadProject } from '../load';
import { scopeKey } from '../scope';
import {
  candidatesOf,
  linesOf,
  nextOf,
  originalOf,
  reasonsOf,
  recentOf,
  refusalOf,
  titlesOf,
  type LineAt,
} from './candidates';
import { rulesOf, type Exclusions } from './exclusions';
import { START, dismiss, rememberShown, setExcluded, snooze, type RediscoveryState } from './state';
import {
  ALICE,
  EVENINGS,
  LENDING,
  LINE,
  PROJECT,
  TODAY,
  VAULT,
  lanternClient,
  lineAt,
  reading,
} from './testing';

const NONE = rulesOf();
const KEY = scopeKey(PROJECT);

function offered(
  loaded: Parameters<typeof candidatesOf>[0],
  {
    day = TODAY,
    state = START,
    exclusions = {},
  }: { day?: string; state?: RediscoveryState; exclusions?: Exclusions } = {},
) {
  return candidatesOf(loaded, { viewer: ALICE, day, state, rules: rulesOf(exclusions) });
}
const ids = (list: ReturnType<typeof offered>) => list.map(({ at }) => at.id);
const kinds = (list: ReturnType<typeof offered>, id: string) =>
  list.find(({ at }) => at.id === id)?.reasons.map((reason) => reason.kind);

/** Why a line has a reason, on a ground of `others`. */
function why(at: LineAt, others: LineAt[] = [], day = TODAY) {
  const original = originalOf(at.record);
  if (!original) throw new Error('no original date');
  return reasonsOf(at, original, {
    day,
    onThisDay: true,
    recent: recentOf(others, day),
    uniqueTitle: titlesOf(reading(at, ...others)),
  });
}

const club = () => loadProject(lanternClient(), PROJECT);

describe('the club’s year', () => {
  it('offers what is a year old today and still holds, never what was replaced', async () => {
    const list = offered(await club());
    // Two lines are from this day last year and still hold. The loan period has more to
    // say for it: a line of last week links to its note.
    expect(ids(list).slice(0, 2)).toEqual([LINE.loans, LINE.stipend]);
    expect(kinds(list, LINE.loans)).toEqual(['on-this-day', 'linked', 'in-force']);
    // The price of a lost book is from the same day, and was replaced in June.
    expect(ids(list)).not.toContain(LINE.lostOld);
    // Old, stated, sourced, and nothing makes it matter today.
    expect(ids(list)).not.toContain(LINE.boxes);
    // Last week's line is news.
    expect(ids(list)).not.toContain(LINE.evening);
  });

  it('keeps the leap day’s line for 28 February, and for the 29th when there is one', async () => {
    const loaded = await club();
    const on = (day: string) =>
      offered(loaded, { day }).find(({ at }) => at.id === LINE.leap)?.reasons[0];
    expect(on('2027-02-28')).toEqual({ kind: 'on-this-day', years: 3, leap: true });
    expect(on('2027-03-01')?.kind).toBe('in-force');
    expect(on('2028-02-28')?.kind).toBe('in-force');
    expect(on('2028-02-29')).toEqual({ kind: 'on-this-day', years: 4, leap: false });
  });

  it('gives a line up on the day it ends', async () => {
    const loaded = await club();
    const on = (day: string) => kinds(offered(loaded, { day }), LINE.closing);
    expect(on('2026-12-03')).toEqual(['in-force']);
    expect(on('2026-12-04')).toEqual(['ends-soon', 'in-force']);
    expect(on('2026-12-17')).toEqual(['ends-soon', 'in-force']);
    expect(on('2026-12-18')).toBeUndefined();
  });

  it('leaves the calendar out when asked to', async () => {
    const list = offered(await club(), { state: { ...START, onThisDay: false } });
    expect(list.flatMap(({ reasons }) => reasons.map((r) => r.kind))).not.toContain('on-this-day');
    expect(kinds(list, LINE.loans)).toEqual(['linked', 'in-force']);
  });

  it('offers nothing of an excluded folder, note, word or source, nor names it as a reason', async () => {
    const loaded = await club();
    for (const exclusions of [
      { folders: ['people'] },
      { notes: ['people/volunteers.md'] },
      { words: ['STIPEND'] },
      { words: ['volunteer talk'] },
      { notes: ['sources/people/Volunteer talk 2025-12-10.md'] },
    ]) {
      const list = offered(loaded, { exclusions });
      expect(ids(list), JSON.stringify(exclusions)).not.toContain(LINE.stipend);
      expect(ids(list)).toContain(LINE.loans);
    }
    // Two words that only meet once the line's tokens are taken out, or its spaces are.
    for (const raw of ['- [fact] salary  increase', '- [fact] salary #stated increase']) {
      const at = lineAt({ raw, record: { date: '2025-12-10' } });
      expect(ids(offered(reading(at)))).toEqual([at.id]);
      expect(ids(offered(reading(at), { exclusions: { words: ['salary increase'] } }))).toEqual([]);
    }
    // A word that the line spells with its vowel marks.
    const voweled = lineAt({
      raw: '- [fact] رَاتِب المتطوعين #stated',
      record: { date: '2025-12-10' },
    });
    expect(ids(offered(reading(voweled)))).toEqual([voweled.id]);
    expect(ids(offered(reading(voweled), { exclusions: { words: ['راتب'] } }))).toEqual([]);
    const coded = lineAt({
      record: {
        date: '2025-12-10',
        anchors: [
          {
            anchor: 'code://example.test/r/salary%20increase.rs@0123456789',
            line: 1,
            drift: 'none',
            basis: 'lines',
          },
        ],
      },
    });
    expect(ids(offered(reading(coded)))).toEqual([coded.id]);
    expect(ids(offered(reading(coded), { exclusions: { words: ['salary increase'] } }))).toEqual(
      [],
    );
    const titled = lineAt({ title: 'Salary  increase', record: { date: '2025-12-10' } });
    expect(ids(offered(reading(titled), { exclusions: { words: ['salary increase'] } }))).toEqual(
      [],
    );
    const quiet = offered(loaded, { exclusions: { notes: [EVENINGS] } });
    expect(kinds(quiet, LINE.loans)).toEqual(['on-this-day', 'in-force']);
  });
});

describe('what cannot be offered', () => {
  const refused = (at: LineAt, day = TODAY) => refusalOf(at, day, NONE);

  it('is what is not a stated claim that holds today', () => {
    expect(refused(lineAt())).toBeUndefined();
    expect(refused(lineAt({ record: { category: 'question' } }))).toBe('not a claim');
    expect(refused(lineAt({ record: { provenance: 'inferred' } }))).toBe('not stated');
    expect(refused(lineAt({ record: { provenance: 'hunch' } }))).toBe('not stated');
    expect(refused(lineAt({ record: { provenance: null } }))).toBe('not stated');
    expect(refused(lineAt({ record: { cut: true } }))).toBe('cut');
    const bare = '- [decision] #stated (by:alice 2025-12-10) src:[[Talk]] @m1 (2025-12-10)';
    expect(refused(lineAt({ raw: bare }))).toBe('empty');
    const later = { from: '2027-01-01' };
    expect(refused(lineAt({ record: { valid: later } }))).toBe('not in effect');
    const over = { from: '2026-01-01', to: TODAY };
    expect(refused(lineAt({ record: { valid: over } }))).toBe('not in effect');
  });

  it('is what a line replaces, also from a later day on, or with no date', () => {
    const by = { vault: VAULT, note: 'new.md', checksum: '', line_id: 'ffffffffffff' };
    expect(refused(lineAt({ record: { superseded_by: [by] } }))).toBe('replaced');
    const until = { from: '2026-05-04', to: '2027-06-01' };
    expect(refused(lineAt({ record: { superseded_by: [by], valid: until } }))).toBe('replaced');
  });

  it('is what is not old by every date it gives', () => {
    const dates = (date: string | undefined, written: string | undefined) => {
      const at = lineAt();
      delete at.record.date;
      delete at.record.written;
      if (date !== undefined) at.record.date = date;
      if (written !== undefined) at.record.written = written;
      return at;
    };
    expect(refused(dates('2026-11-10', '2026-11-10'))).toBeUndefined();
    expect(refused(dates('2026-11-11', '2026-11-10'))).toBe('too recent');
    // Said long ago and written down this week: it is news.
    expect(refused(dates('2025-01-01', '2026-12-08'))).toBe('too recent');
    expect(refused(dates('2025-01-01', undefined))).toBeUndefined();
    expect(refused(dates(undefined, '2025-01-01'))).toBeUndefined();
    expect(refused(dates(undefined, undefined))).toBe('no original date');
    // Decided and written down last year, and in force since last week.
    const starts = lineAt({ record: { valid: { from: '2026-12-01' } } });
    expect(refused(starts)).toBe('too recent');
    // November as a whole may be ten days ago.
    expect(refused(dates('2026-11', undefined))).toBe('too recent');
    expect(refused(dates('2026-10', undefined))).toBeUndefined();
  });

  it('is what cites nothing that can be opened, or code that changed since', () => {
    const anchor = (drift: 'none' | 'changed' | 'gone' | 'unresolved') => ({
      anchor: 'code://example.test/r/a.rs@0123456789',
      line: 1,
      drift,
      basis: 'lines' as const,
    });
    const gone = { target: 'Lost', resolved: false };
    const there = { target: 'Talk', resolved: true };
    const of = (record: LineAt['record'] | object) => refused(lineAt({ record }));
    expect(of({ sources: [gone] })).toBe('nothing to open');
    expect(of({ sources: [], unsourced: 'my call' })).toBe('nothing to open');
    expect(of({ sources: [gone, there] })).toBeUndefined();
    expect(of({ sources: [], anchors: [anchor('none')] })).toBeUndefined();
    expect(of({ sources: [], anchors: [anchor('unresolved')] })).toBe('nothing to open');
    expect(of({ sources: [there], anchors: [anchor('changed')] })).toBe('nothing to open');
    expect(of({ sources: [there], anchors: [anchor('none'), anchor('gone')] })).toBe(
      'nothing to open',
    );
  });

  it('is what an open contradiction disputes, even one the person left out', () => {
    const at = lineAt({ record: { date: '2025-12-10', written: '2025-12-10' } });
    const dispute = (record: object = {}) =>
      lineAt({
        note: 'disputes.md',
        title: 'Disputes',
        record: {
          category: 'contradiction',
          pointers: [{ type: 'contradicts', target: 'Old', line_id: at.id, resolved: true }],
          ...record,
        },
      });
    expect(ids(offered(reading(at)))).toEqual([at.id]);
    // One that is to be replaced on the 20th disputes it until then.
    const next = lineAt({
      note: 'answers.md',
      title: 'Answers',
      record: { category: 'supersedes', valid: { from: '2026-12-20' } },
    });
    const replaced = dispute({
      valid: { from: '2026-05-04', to: '2026-12-20' },
      superseded_by: [next.record.loc],
    });
    const onceReplaced = reading(
      { ...at, record: { ...at.record, category: 'decision' } },
      replaced,
      next,
    );
    expect(ids(offered(onceReplaced, { day: '2026-12-19' }))).not.toContain(at.id);
    expect(ids(offered(onceReplaced, { day: '2026-12-20' }))).toContain(at.id);
    // Also when it has an end of its own, which is not the day it is replaced.
    const ending = {
      ...replaced,
      raw: '- [contradiction] @effective[2026-05-04,2027-06-01) It is not #stated',
      record: { ...replaced.record, valid: { from: '2026-05-04', to: '2027-06-01' } },
    };
    const decided = { ...at, record: { ...at.record, category: 'decision' } };
    const own = reading(decided, ending, next);
    expect(ids(offered(own, { day: '2026-12-19' }))).not.toContain(at.id);
    expect(ids(offered(own, { day: '2026-12-20' }))).toContain(at.id);
    expect(ids(offered(reading(at, dispute())))).toEqual([]);
    const hidden = { exclusions: { notes: ['disputes.md'] } };
    expect(ids(offered(reading(at, dispute()), hidden))).toEqual([]);
    // Its replacement was not read: it is over on the day the server says, and not before.
    const unread = [{ vault: VAULT, note: 'x.md', checksum: '' }];
    const until = (to: string) =>
      reading(at, dispute({ superseded_by: unread, valid: { from: '2026-05-04', to } }));
    expect(ids(offered(until(TODAY)))).toEqual([at.id]);
    expect(ids(offered(until('2026-12-11')))).toEqual([]);
    expect(ids(offered(reading(at, dispute({ superseded_by: unread }))))).toEqual([]);
    // One that opens later is known already.
    expect(ids(offered(reading(at, dispute({ valid: { from: '2026-12-20' } }))))).toEqual([]);
  });
});

describe('why a line matters today', () => {
  const recent = (raw: string, record: object = {}, note = 'week.md') =>
    lineAt({
      note,
      title: 'This week',
      raw,
      record: { written: '2026-12-08', date: '2026-12-08', sources: [], ...record },
    });

  it('is never made up: a good old line with no reason has none', () => {
    expect(why(lineAt())).toEqual([]);
    expect(ids(offered(reading(lineAt(), lineAt())))).toEqual([]);
    expect(ids(offered(reading()))).toEqual([]);
  });

  it('is a recent link to its note, by title or path, not from the note itself', () => {
    const at = lineAt();
    const by = { note: 'week.md', title: 'This week', written: '2026-12-08' };
    for (const link of ['[[Old]]', '[[Old|the old one]]', '[[notes/old.md]]', '[[notes/old]]']) {
      const other = recent(`- [plan] Build on ${link} #stated`);
      expect(why(at, [other]), link).toEqual([{ kind: 'linked', by: { ...by, line: other.id } }]);
    }
    expect(why(at, [recent('- [plan] Build on [[Older]] #stated')])).toEqual([]);
    expect(why(at, [recent('- [plan] As [[Old]] says #stated', {}, at.note)])).toEqual([]);
    // Cited is not linked.
    expect(why(at, [recent('- [plan] New #stated src:[[Old]]')])).toEqual([]);
  });

  it('does not guess between two notes of one title', () => {
    const at = lineAt();
    const twin = lineAt({ note: 'notes/other.md' });
    expect(why(at, [recent('- [plan] Build on [[Old]] #stated'), twin])).toEqual([]);
    expect(why(at, [recent('- [plan] On [[notes/old.md]] #stated'), twin])).toHaveLength(1);
  });

  it('counts two weeks as recent, up to today, by the day a line was written down', () => {
    const at = lineAt();
    const on = (written: string | undefined) =>
      why(at, [recent('- [plan] Build on [[Old]] #stated', { written })]).length;
    expect(on('2026-11-26')).toBe(1);
    expect(on('2026-11-25')).toBe(0);
    expect(on(TODAY)).toBe(1);
    expect(on('2026-12-11')).toBe(0);
    expect(on('2026-12')).toBe(0);
    expect(on(undefined)).toBe(0);
  });

  it('is an endorsement of the line itself, or a source cited again', () => {
    const at = lineAt();
    const pointer = (line_id: string, resolved = true) => ({
      pointers: [{ type: 'endorses', target: 'Old', line_id, resolved }],
    });
    expect(why(at, [recent('- [endorsed] Yes', pointer(at.id))])[0]?.kind).toBe('endorsed');
    expect(why(at, [recent('- [endorsed] Yes', pointer('0123456789ab'))])).toEqual([]);
    expect(why(at, [recent('- [endorsed] Yes', pointer(at.id, false))])).toEqual([]);
    const cites = (target: string, resolved = true) => ({ sources: [{ target, resolved }] });
    expect(why(at, [recent('- [fact] Red', cites('Talk 2026-05-04'))])[0]).toMatchObject({
      kind: 'same-source',
      source: 'Talk 2026-05-04',
    });
    expect(why(at, [recent('- [fact] Red', cites('Another talk'))])).toEqual([]);
    expect(why(at, [recent('- [fact] Red', cites('Talk 2026-05-04', false))])).toEqual([]);
  });

  it('is a decision that has been in force for ninety days, and no other line', () => {
    const since = (category: string, from: string) =>
      why(lineAt({ record: { category, valid: { from } } }));
    expect(since('decision', '2026-09-11')).toEqual([
      { kind: 'in-force', since: '2026-09-11', days: 90 },
    ]);
    expect(since('decision', '2026-09-12')).toEqual([]);
    expect(since('supersedes', '2026-05-04')).toHaveLength(1);
    expect(since('fact', '2025-05-04')).toEqual([]);
  });
});

describe('the choice', () => {
  const decisions = Array.from({ length: 6 }, (_, i) =>
    lineAt({ note: `notes/${String(i)}.md`, title: String(i), record: { category: 'decision' } }),
  );
  const loaded = reading(...decisions);

  it('is the same for the same day, and moves through all of them before one comes again', () => {
    let state = START;
    const seen: string[] = [];
    for (let i = 0; i < 6; i += 1) {
      const day = `2026-12-${String(10 + i)}`;
      const [next] = nextOf(offered(loaded, { day, state }), state, KEY, day);
      expect(nextOf(offered(loaded, { day, state }), state, KEY, day)[0]?.at.id).toBe(next?.at.id);
      if (!next) throw new Error(`nothing on ${day}`);
      seen.push(next.at.id);
      state = rememberShown(state, PROJECT, day, { note: next.at.note, line: next.at.id });
    }
    expect(new Set(seen).size).toBe(6);
    // Sparse from here on: silence, until the first has rested for thirty days.
    const next = (day: string) => nextOf(offered(loaded, { day, state }), state, KEY, day);
    expect(next('2026-12-16')).toEqual([]);
    expect(next('2027-01-09')).toEqual([]);
    expect(next('2027-01-10').map(({ at }) => at.id)).toEqual([seen[0]]);
  });

  it('does not start with the same line every day', () => {
    const firsts = new Set(
      Array.from(
        { length: 20 },
        (_, i) => offered(loaded, { day: `2026-12-${String(10 + i)}` })[0]?.at.id,
      ),
    );
    expect(firsts.size).toBeGreaterThan(2);
  });

  it('skips the dismissed and the snoozed, and brings the snoozed back first', () => {
    const [a, b] = decisions;
    if (!a || !b) throw new Error('no lines');
    const ref = (at: LineAt) => ({ note: at.note, line: at.id });
    let state = dismiss(START, VAULT, ref(a));
    state = snooze(rememberShown(state, PROJECT, TODAY, ref(b)), VAULT, ref(b), '2026-12-17');
    expect(ids(offered(loaded, { state }))).not.toContain(a.id);
    expect(ids(offered(loaded, { state, day: '2026-12-16' }))).not.toContain(b.id);
    const back = nextOf(offered(loaded, { state, day: '2026-12-18' }), state, KEY, '2026-12-18');
    // Though it was offered a week ago.
    expect(back[0]?.at.id).toBe(b.id);
    expect(back[0]?.reasons[0]).toEqual({ kind: 'snoozed', since: '2026-12-17' });
  });

  it('is only among the lines that were read', async () => {
    const whole = await club();
    const partly = { ...whole, notes: whole.notes.filter((note) => note.path !== LENDING) };
    expect(ids(offered(partly))).not.toContain(LINE.loans);
    expect(linesOf(partly).some((at) => at.note === LENDING)).toBe(false);
    // The person's own exclusions are passed as rules, by the hook.
    const own = setExcluded(START, VAULT, 'folders', 'people', true).vaults[VAULT];
    const rules = rulesOf({ folders: own?.folders });
    const list = candidatesOf(whole, { viewer: ALICE, day: TODAY, state: START, rules });
    expect(ids(list)).not.toContain(LINE.stipend);
  });
});
