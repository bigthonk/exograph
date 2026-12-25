// The comparison's rules on the Harbor case of eval/time_axes (harbor.ts) and on lines
// with a date missing.

import { describe, expect, it } from 'vitest';

import type { NoteLoc, ObsLine } from '../api/generated';
import { rawLine } from '../provenance';
import { HARBOR_LINES, HARBOR_READ } from './harbor';
import { without } from './test-helpers';
import {
  COMPARE_OPEN,
  DIFF_TOKENS,
  DIFF_WORDS,
  changedWords,
  changesOf,
  compareValue,
  daysBetween,
  effectOn,
  effectText,
  hindsight,
  isDay,
  neverApplied,
  pickChange,
  rangeText,
  readCompare,
  recording,
  recordingText,
  replacedNames,
  replaces,
  span,
  stampedBy,
  stampText,
  unmarked,
  unnamedChanges,
  type Side,
} from './model';

const sides: Side[] = (HARBOR_READ.lines ?? []).map((line) => ({
  line,
  raw: rawLine(HARBOR_READ, line),
}));
function lineOf(id: string): ObsLine {
  const side = sides.find((s) => s.line.loc.line_id === id);
  if (!side) throw new Error(`no line ${id}`);
  return side.line;
}
const first = lineOf(HARBOR_LINES.first);
const late = lineOf(HARBOR_LINES.late);
const undated = lineOf(HARBOR_LINES.undated);
const unstamped = lineOf(HARBOR_LINES.unstamped);

describe('changes of a note', () => {
  it('pairs each replaced line with the line that replaced it', () => {
    const changes = changesOf(sides);
    expect(changes).toHaveLength(1);
    expect(changes[0]?.before.line.loc.line_id).toBe(HARBOR_LINES.first);
    expect(changes[0]?.after.line_id).toBe(HARBOR_LINES.late);
  });

  it('lists every replacement of a line, and none from another vault or without an id', () => {
    const by = (line_id: string | undefined, vault = first.loc.vault): NoteLoc => ({
      ...first.loc,
      vault,
      ...(line_id === undefined ? {} : { line_id }),
    });
    const noId = without(first.loc, 'line_id');
    const twice: Side = {
      raw: undefined,
      line: { ...first, superseded_by: [by('aaa'), by('bbb', 'org'), noId, by('ccc')] },
    };
    expect(changesOf([twice]).map((c) => c.after.line_id)).toEqual(['aaa', 'ccc']);
    // A line the server gives no id cannot be named in the address.
    expect(changesOf([{ raw: undefined, line: { ...twice.line, loc: noId } }])).toEqual([]);
    // Replaced, with no pair to show, is not the same as not replaced.
    const unnamed: Side = { raw: undefined, line: { ...first, superseded_by: [noId] } };
    expect(changesOf([unnamed])).toEqual([]);
    expect(unnamedChanges([unnamed])).toBe(1);
    expect(unnamedChanges([twice])).toBe(0);
    expect(unnamedChanges(sides)).toBe(0);
  });

  it('reads what a line says it replaces from its own pointers, and the server’s word on their names', () => {
    const late = sides.find((s) => s.line.loc.line_id === HARBOR_LINES.late);
    if (!late) throw new Error('the fixture has no late line');
    const self = 'decisions/harbor-refunds.md';
    const none = { here: 0, unread: 0, elsewhere: [], unsure: [], pending: 0, unresolved: 0 };
    const mine = () => self;
    // The server says its pointer names this note, and the line is among those read.
    expect(replaces(late.line, sides, self, mine)).toEqual({ ...none, here: 1 });
    // The same pointer when that line was not read: unread, and not another note.
    const others = sides.filter((s) => s.line.loc.line_id !== HARBOR_LINES.first);
    expect(replaces(late.line, others, self, mine)).toEqual({ ...none, unread: 1 });
    // A name the server gives to another note is elsewhere, whatever this note is called
    // and whatever ids it holds: nothing is matched to a title here.
    expect(replaces(late.line, sides, self, () => 'Harbor refunds.md')).toEqual({
      ...none,
      elsewhere: ['Harbor refunds'],
    });
    // Not answered yet, and not answerable: neither this note nor another.
    expect(replaces(late.line, sides, self, () => undefined)).toEqual({ ...none, pending: 1 });
    expect(replaces(late.line, sides, self, () => null)).toEqual({
      ...none,
      unsure: ['Harbor refunds'],
    });
    const unresolved = {
      ...late.line,
      pointers: late.line.pointers.map((p) => ({ ...p, resolved: false })),
    };
    expect(replaces(unresolved, others, self, mine)).toEqual({ ...none, unresolved: 1 });
    expect(replacedNames(late.line)).toEqual(['Harbor refunds']);
    expect(replacedNames(unresolved)).toEqual([]);
    // A line with no supersedes pointer replaces nothing.
    expect(replaces(first, sides, self, mine)).toEqual(none);
    expect(replacedNames(first)).toEqual([]);
  });
});

describe('the address', () => {
  const changes = changesOf(sides);

  it('names both sides, and reads them back', () => {
    const value = compareValue(changes[0] ?? null);
    expect(value).toBe(`${HARBOR_LINES.first}..${HARBOR_LINES.late}`);
    expect(readCompare(value)).toEqual({ before: HARBOR_LINES.first, after: HARBOR_LINES.late });
    expect(compareValue(null)).toBe(COMPARE_OPEN);
    for (const none of [null, '', COMPARE_OPEN, 'a..', '..b', 'a..b..c', 'a b..c', 'a..b@']) {
      expect(readCompare(none)).toBeNull();
    }
  });

  it('names the replacement’s note when it is another: a line id is unique only in its note', () => {
    const [first] = sides;
    if (!first) throw new Error('the fixture has no line');
    const at = (note: string) => ({ ...first.line.loc, note, line_id: 'bbbbbbbbbbbb' });
    const own = at(first.line.loc.note);
    const east = at('decisions/east.md');
    const west = at('decisions/west.md');
    const three = changesOf([
      { raw: undefined, line: { ...first.line, superseded_by: [east, west, own] } },
    ]);
    const values = three.map(compareValue);
    expect(values).toEqual([
      `${HARBOR_LINES.first}..bbbbbbbbbbbb@decisions/east.md`,
      `${HARBOR_LINES.first}..bbbbbbbbbbbb@decisions/west.md`,
      `${HARBOR_LINES.first}..bbbbbbbbbbbb`,
    ]);
    // Each value reads back to its own change, so every one can be shown and restored.
    expect(values.map((value) => pickChange(three, readCompare(value), null))).toEqual([0, 1, 2]);
    expect(readCompare(values[1] ?? null)).toEqual({
      before: HARBOR_LINES.first,
      after: 'bbbbbbbbbbbb',
      note: 'decisions/west.md',
    });
    // A selected line is the replacement only of a change within its own note.
    expect(pickChange(three, null, 'bbbbbbbbbbbb')).toBe(2);
    expect(pickChange(three.slice(0, 2), null, 'bbbbbbbbbbbb')).toBe(-1);
  });

  it('shows the pair named, else the selected line’s change, else the first', () => {
    const pair = { before: HARBOR_LINES.first, after: HARBOR_LINES.late };
    expect(pickChange(changes, pair, null)).toBe(0);
    // The pair wins over a selected line that is part of no change.
    expect(pickChange(changes, pair, HARBOR_LINES.unstamped)).toBe(0);
    // The selected line, as the line replaced or as its replacement.
    expect(pickChange(changes, null, HARBOR_LINES.first)).toBe(0);
    expect(pickChange(changes, null, HARBOR_LINES.late)).toBe(0);
    // A pair the note no longer holds is not another pair: nothing is shown under its name.
    expect(pickChange(changes, { before: 'gone', after: 'gone' }, HARBOR_LINES.late)).toBe(-1);
    expect(pickChange(changes, { ...pair, note: 'decisions/west.md' }, null)).toBe(-1);
    // A line in view that is part of no change shows no other change in its place.
    expect(pickChange(changes, null, HARBOR_LINES.unstamped)).toBe(-1);
    expect(pickChange(changes, null, null)).toBe(0);
    expect(pickChange([], pair, null)).toBe(-1);
    // A line the address names alone is the line in view, before the selected one.
    expect(readCompare(HARBOR_LINES.unstamped)).toEqual({ only: HARBOR_LINES.unstamped });
    expect(pickChange(changes, { only: HARBOR_LINES.unstamped }, HARBOR_LINES.first)).toBe(-1);
    expect(pickChange(changes, { only: HARBOR_LINES.first }, null)).toBe(0);
  });
});

describe('days', () => {
  it('counts whole days between two days, and nothing between anything else', () => {
    expect(daysBetween('2026-02-16', '2026-03-10')).toBe(22);
    expect(daysBetween('2026-03-10', '2026-02-16')).toBe(-22);
    expect(daysBetween('2026-03-28', '2026-03-30')).toBe(2);
    expect(daysBetween('2026-02', '2026-03-10')).toBeUndefined();
    expect(daysBetween(undefined, '2026-03-10')).toBeUndefined();
    expect(isDay('2026-02-30')).toBe(false);
    expect(isDay('2026-02-28')).toBe(true);
    expect(isDay('2026-02-28T10:00:00Z')).toBe(false);
  });
});

describe('a line’s stamp, against the start of its range', () => {
  it('calls the late correction backdated by 22 days', () => {
    expect(recording(late)).toEqual({
      kind: 'late',
      written: '2026-03-10',
      from: '2026-02-16',
      days: 22,
    });
    expect(recording(first)).toEqual({ kind: 'same', written: '2026-02-02' });
    expect(recordingText('replacement', late)).toBe(
      'The replacement applies from 2026-02-16 and is stamped 2026-03-10, 22 days later.',
    );
    expect(recordingText('earlier line', first)).toBe(
      'The earlier line is stamped 2026-02-02, the day its range starts.',
    );
  });

  it('says a line written ahead of its effect was', () => {
    const ahead = { written: '2026-02-10', valid: { from: '2026-02-11' } };
    expect(recording(ahead)).toMatchObject({ kind: 'ahead', days: 1 });
    expect(recordingText('replacement', ahead)).toBe(
      'The replacement is stamped 2026-02-10, 1 day before its range starts, on 2026-02-11.',
    );
    // A start that is still to come is not said to have happened.
    const planned = { written: '2026-12-20', valid: { from: '2027-01-01' } };
    expect(recordingText('replacement', planned)).toBe(
      'The replacement is stamped 2026-12-20, 12 days before its range starts, on 2027-01-01.',
    );
    expect(effectText(planned, null, '2026-12-23')).toBe('Not yet in effect now');
    for (const line of [late, first, planned, undated, unstamped]) {
      expect(recordingText('replacement', line)).not.toMatch(/took effect/);
    }
  });

  it('never fills a missing stamp or a missing effective date from another date', () => {
    // A stamp and nothing else: the stamp is not when it applied.
    expect(recording(undated)).toEqual({ kind: 'stamped', written: '2026-02-05' });
    expect(recordingText('replacement', undated)).toBe(
      'The replacement is stamped 2026-02-05. It has no effective date, so nothing says from when it applies.',
    );
    // Dated, with no stamp: its dates are not when it was written.
    expect(unstamped.date).toBe('2026-02-02');
    expect(recording(unstamped)).toEqual({ kind: 'unknown' });
    expect(recordingText('replacement', unstamped)).toBe(
      'The replacement applies from 2026-02-02. It has no stamp, so when it was written down is unknown.',
    );
    expect(recordingText('replacement', {})).toBe(
      'The replacement has no effective date and no stamp: when it applied and when it was written down are both unknown.',
    );
    // A month has no day to count from, but a stamp after all of it is still later.
    expect(recording({ written: '2026-03-10', valid: { from: '2026-02' } })).toEqual({
      kind: 'late',
      written: '2026-03-10',
      from: '2026-02',
    });
    expect(
      recordingText('replacement', { written: '2026-03-10', valid: { from: '2026-02' } }),
    ).toBe('The replacement applies from 2026-02 and is stamped 2026-03-10, which is later.');
    expect(recording({ written: '2026', valid: { from: '2027-01-05' } }).kind).toBe('ahead');
    // A start written as a month stands for its first day, as it does for the day shown:
    // a stamp later in that month is after it.
    const month = { written: '2026-02-16', valid: { from: '2026-02' } };
    expect(effectOn(month, '2026-02-10')).toBe('applies');
    expect(recording(month)).toEqual({ kind: 'late', written: '2026-02-16', from: '2026-02' });
    expect(recordingText('replacement', month)).toBe(
      'The replacement applies from 2026-02 and is stamped 2026-02-16, which is later.',
    );
    expect(hindsight('2026-02-10', [{ role: 'replacement', line: month }])).toMatch(
      /whose stamp is 2026-02-16, 6 days later\.$/,
    );
    // A stamp of the month its start is in is neither before it nor after it.
    expect(recording({ written: '2026-02', valid: { from: '2026-02-16' } })).toEqual({
      kind: 'stamped',
      written: '2026-02',
    });
    expect(
      recordingText('replacement', { written: '2026-02', valid: { from: '2026-02-16' } }),
    ).toBe('The replacement applies from 2026-02-16 and is stamped 2026-02.');
  });

  it('holds a stamp against no start when the line never applied', () => {
    // An end before the start, or equal dates with no replacement on record.
    for (const valid of [
      { from: '2026-03-01', to: '2026-02-16' },
      { from: '2026-03-01', to: '2026-03-01' },
    ]) {
      const line = { written: '2026-03-10', valid };
      expect(neverApplied(line)).toBe(true);
      expect(recording(line)).toEqual({ kind: 'stamped', written: '2026-03-10' });
      expect(recordingText('earlier line', line)).toBe(
        `The earlier line never applied: it would start on 2026-03-01, and its range ends on ${valid.to}. It is stamped 2026-03-10.`,
      );
      expect(recordingText('earlier line', { valid })).toBe(
        `The earlier line never applied: it would start on 2026-03-01, and its range ends on ${valid.to}. It has no stamp, so when it was written down is unknown.`,
      );
      for (const day of ['2026-02-10', '2026-02-20', '2026-03-01', '2026-03-05']) {
        expect(effectOn(line, day)).toBe('never');
      }
      expect(effectText(line, '2026-03-05', '2026-12-23')).toBe(
        'Never applied: its range holds no day',
      );
      expect(rangeText(line)).toBe(
        `never: it would start on 2026-03-01, and its range ends on ${valid.to}`,
      );
    }
    expect(neverApplied({ valid: { from: '2026-03-01', to: '2026-03-02' } })).toBe(false);
    expect(neverApplied({ valid: { from: '2026-03-01' } })).toBe(false);
    expect(neverApplied({})).toBe(false);
  });

  it('keeps the start of a same-day correction without counting both lines in as_of', () => {
    const valid = { from: '2026-02-16', to: '2026-02-16' };
    const next = { loc: { ...late.loc, line_id: '111111111111' }, valid: { from: '2026-02-16' } };
    const line = {
      ...late,
      valid,
      superseded_by: [next.loc],
      startOf: (loc: NoteLoc) => (loc === next.loc ? next.valid.from : undefined),
    };
    expect(neverApplied(line)).toBe(false);
    expect(neverApplied({ ...line, startOf: () => undefined })).toBe(false);
    expect(neverApplied({ ...line, startOf: () => null })).toBe(true);
    // The server may have cut the first replacement out of the list.
    expect(neverApplied({ ...line, cut: true, startOf: () => '2026-02-20' })).toBe(false);
    expect(neverApplied({ ...line, cut: true, startOf: () => '2026-02-10' })).toBe(true);
    expect(effectOn(line, '2026-02-15')).toBe('not-yet');
    expect(effectOn(line, '2026-02-16')).toBe('ended');
    expect(effectOn(line, '2026-02-17')).toBe('ended');
    expect(recordingText('replacement', line)).toBe(
      'The replacement applies on 2026-02-16 only and is stamped 2026-03-10, 22 days later.',
    );
    // An explicit end says nothing about when a replacement started.
    const raw = '- [fact] @effective[2026-02-16,2026-02-16) Limit is 80 #stated';
    expect(neverApplied({ ...line, raw })).toBe(true);
  });

  it('gives the range the server gave, which is the one the day is held against', () => {
    // An explicit end later than the replacement's start stands: the line still applies.
    const explicit = { ...first, valid: { from: '2026-02-02', to: '2026-04-01' } };
    expect(rangeText(explicit)).toBe('2026-02-02 until 2026-04-01');
    expect(effectOn(explicit, '2026-02-20')).toBe('applies');
    expect(rangeText({ valid: { from: '2026-02-16' } })).toBe('from 2026-02-16, with no end');
    expect(rangeText({ ...first, valid: { from: '2026-02-16' } })).toBe(
      'from 2026-02-16, with no end on record, though a line replaces it',
    );
    expect(rangeText({})).toBeNull();
  });
});

describe('a date that is a month or a year', () => {
  it('covers its first day to its last', () => {
    expect(span('2026-02-16')).toEqual({ first: '2026-02-16', last: '2026-02-16' });
    expect(span('2026-02')).toEqual({ first: '2026-02-01', last: '2026-02-28' });
    expect(span('2028-02')).toEqual({ first: '2028-02-01', last: '2028-02-29' });
    expect(span('2026')).toEqual({ first: '2026-01-01', last: '2026-12-31' });
    // Years below 100 are years, not the 1900s.
    expect(span('0099-02')).toEqual({ first: '0099-02-01', last: '0099-02-28' });
    expect(span('0096-02')).toEqual({ first: '0096-02-01', last: '0096-02-29' });
    expect(span('1900-02')?.last).toBe('1900-02-28');
    expect(span('2000-02')?.last).toBe('2000-02-29');
    expect(span('2026-04')?.last).toBe('2026-04-30');
    for (const none of [undefined, '', '2026-13', '2026-00', '2026-02-30', 'soon', '2026-2']) {
      expect(span(none)).toBeUndefined();
    }
  });
});

describe('a side on the day shown', () => {
  it('reads the effective range as the atlas reads as_of: from inclusive, to exclusive', () => {
    expect(effectOn(first, '2026-02-01')).toBe('not-yet');
    expect(effectOn(first, '2026-02-02')).toBe('applies');
    expect(effectOn(first, '2026-02-15')).toBe('applies');
    expect(effectOn(first, '2026-02-16')).toBe('ended');
    expect(effectOn(late, '2026-02-15')).toBe('not-yet');
    expect(effectOn(late, '2026-02-16')).toBe('applies');
    expect(effectOn(undated, '2026-02-20')).toBe('undated');
  });

  it('answers each question of eval/time_axes about a day in effect, not in writing', () => {
    // applied-feb-14: 50. applied-feb-20: 80, though nobody had written it (known-feb-20).
    expect(effectOn(first, '2026-02-14')).toBe('applies');
    expect(effectOn(late, '2026-02-14')).toBe('not-yet');
    expect(effectOn(late, '2026-02-20')).toBe('applies');
    expect(stampedBy(late, '2026-02-20')).toBe('after');
    expect(stampedBy(first, '2026-02-20')).toBe('by');
    expect(stampedBy(late, '2026-03-10')).toBe('by');
    expect(stampedBy(unstamped, '2026-12-31')).toBe('unknown');
  });

  it('says so in words, for a day and for now', () => {
    expect(effectText(late, '2026-02-20', '2026-12-23')).toBe('Applies on 2026-02-20');
    expect(effectText(late, null, '2026-12-23')).toBe('Applies now');
    expect(effectText(first, null, '2026-12-23')).toBe('No longer in effect now');
    expect(effectText(late, '2026-02-01', '2026-12-23')).toBe('Not yet in effect on 2026-02-01');
    expect(effectText(undated, null, '2026-12-23')).toBe(
      'No effective date: nothing says when it applies',
    );
    expect(effectText(undated, '2026-02-20', '2026-12-23')).toBe(
      'No effective date: cannot be placed on 2026-02-20',
    );
    expect(stampText(late, '2026-02-20')).toBe('Stamped after 2026-02-20');
    expect(stampText(first, '2026-02-20')).toBe('Stamped on or before 2026-02-20');
    // A month says which side of a day it is on only when the day is outside it.
    expect(stampedBy({ written: '2026-03' }, '2026-02-20')).toBe('after');
    expect(stampedBy({ written: '2026-01' }, '2026-02-20')).toBe('by');
    expect(stampedBy({ written: '2026-02' }, '2026-02-20')).toBe('unclear');
    expect(stampedBy({ written: '2026-02' }, '2026-02-28')).toBe('by');
    expect(stampedBy({ written: 'soon' }, '2026-02-20')).toBe('unclear');
    expect(stampText({ written: '2026-02' }, '2026-02-20')).toBe(
      'Its stamp, 2026-02, does not say whether before or after 2026-02-20',
    );
    expect(stampedBy({}, '2026-02-20')).toBe('unknown');
    expect(stampText(unstamped, '2026-02-20')).toBe(
      'No stamp: unknown whether written by 2026-02-20',
    );
  });

  it('warns only where a side applies on the day and its stamp is after it', () => {
    const pair = [
      { role: 'earlier line' as const, line: first },
      { role: 'replacement' as const, line: late },
    ];
    expect(hindsight('2026-02-20', pair)).toBe(
      'The view of 2026-02-20 shows what is now recorded as applying on that day, not what had been written by then. It shows the replacement, whose stamp is 2026-03-10, 18 days later. The earlier line carries a stamp of that day or before, 2026-02-02.',
    );
    // Before the change took effect, and once it was written down, there is nothing to warn of.
    expect(hindsight('2026-02-14', pair)).toBeNull();
    expect(hindsight('2026-03-10', pair)).toBeNull();
    // No stamp is not a later stamp: nothing is claimed about it.
    const noStamp = without(late, 'written');
    expect(hindsight('2026-02-20', [{ role: 'replacement', line: noStamp }])).toBeNull();
    // What the other side's stamp says is told as it is: later too, or not there.
    const lateFirst = { ...first, written: '2026-02-25' };
    expect(
      hindsight('2026-02-20', [
        { role: 'earlier line', line: lateFirst },
        { role: 'replacement', line: late },
      ]),
    ).toMatch(/18 days later\. The earlier line carries a later stamp too, 2026-02-25\.$/);
    expect(
      hindsight('2026-02-20', [
        { role: 'earlier line', line: without(first, 'written') },
        { role: 'replacement', line: late },
      ]),
    ).toMatch(
      /18 days later\. The earlier line has no stamp, so nothing says whether it had been written by then\.$/,
    );
    // Both sides can have been written late.
    const both = [
      {
        role: 'earlier line' as const,
        line: { written: '2026-03-01', valid: { from: '2026-02-01' } },
      },
      {
        role: 'replacement' as const,
        line: { written: '2026-03-02', valid: { from: '2026-02-01' } },
      },
    ];
    expect(hindsight('2026-02-20', both)).toBe(
      'The view of 2026-02-20 shows what is now recorded as applying on that day, not what had been written by then. It shows the earlier line, whose stamp is 2026-03-01, 9 days later, and the replacement, whose stamp is 2026-03-02, 10 days later.',
    );
  });
});

describe('changed words', () => {
  const marked = (parts: ReadonlyArray<{ text: string; changed: boolean }>) =>
    parts.filter((p) => p.changed).map((p) => p.text);

  it('marks what differs, and keeps every word of both lines', () => {
    const before = 'The Harbor refund limit is 50 euros';
    const after = 'The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]]';
    const words = changedWords(before, after);
    expect(marked(words.before)).toEqual(['50']);
    expect(marked(words.after)).toEqual(['80', '; replaces [[Harbor refunds#^0ca6a6b41913]]']);
    expect(words.before.map((p) => p.text).join('')).toBe(before);
    expect(words.after.map((p) => p.text).join('')).toBe(after);
  });

  it('marks nothing in equal lines, and everything in lines with no word in common', () => {
    expect(marked(changedWords('The launch is Friday.', 'The launch is Friday.').after)).toEqual(
      [],
    );
    const apart = changedWords('Ship it', 'Wait for review');
    expect(marked(apart.before)).toEqual(['Ship it']);
    expect(marked(apart.after)).toEqual(['Wait for review']);
    expect(changedWords('', 'New').before).toEqual([]);
  });

  it('marks both lines from one alignment: what is left unmarked is the same words', () => {
    const kept = (parts: { text: string; changed: boolean }[]) =>
      parts
        .filter((p) => !p.changed)
        .map((p) => p.text.trim())
        .filter((text) => text !== '');
    for (const [a, b] of [
      ['red blue', 'blue red'],
      ['a b c d', 'd c b a'],
      ['x one y two', 'two x one y'],
    ] as const) {
      const both = changedWords(a, b);
      expect(kept(both.before)).toEqual(kept(both.after));
    }
  });

  it('shows a line of more than 300 words whole, unmarked, and says so', () => {
    const of = (count: number) =>
      Array.from({ length: count }, (_, i) => `w${String(i)}`).join(' ');
    expect(DIFF_WORDS).toBe(300);
    const long = changedWords(of(301), 'short');
    expect(long.marked).toBe(false);
    expect(long.before).toEqual([{ text: of(301), changed: false }]);
    expect(long.after).toEqual([{ text: 'short', changed: false }]);
    // Marks alone do not get past the limit: the work is bounded whatever a line is made of.
    expect(DIFF_TOKENS).toBe(600);
    const started = Date.now();
    const marks = changedWords('! '.repeat(10_000), '? '.repeat(10_000));
    expect(marks.marked).toBe(false);
    expect(Date.now() - started).toBeLessThan(1000);
    expect(changedWords('! '.repeat(600), '? '.repeat(600)).marked).toBe(true);
    expect(changedWords('! '.repeat(601), '?').marked).toBe(false);
    // Marks of punctuation are compared, and are not words: 151 sentences of one word fit.
    const yes = changedWords(Array.from({ length: 151 }, () => 'Yes.').join(' '), 'Yes. No.');
    expect(yes.marked).toBe(true);
    // Words are counted, not the spaces between them.
    const fits = changedWords(of(300), `${of(299)} other`);
    expect(fits.marked).toBe(true);
    expect(marked(fits.before)).toEqual(['w299']);
    expect(unmarked('a', undefined)).toEqual({
      before: [{ text: 'a', changed: false }],
      after: [],
      marked: false,
    });
  });
});
