// The comparison's rules on the Harbor case of eval/time_axes (harbor.ts) and on lines
// with a date missing.

import { describe, expect, it } from 'vitest';

import type { NoteLoc, ObsLine } from '../api/generated';
import { rawLine } from '../provenance';
import { HARBOR_LINES, HARBOR_READ } from './harbor';
import { without } from './test-helpers';
import {
  COMPARE_OPEN,
  barePath,
  changedWords,
  changesOf,
  compareValue,
  daysBetween,
  effectOn,
  effectText,
  hindsight,
  isDay,
  pickChange,
  readCompare,
  recording,
  recordingText,
  writtenBy,
  writtenText,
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
  });
});

describe('the address', () => {
  const changes = changesOf(sides);

  it('names both sides, and reads them back', () => {
    const value = compareValue(changes[0] ?? null);
    expect(value).toBe(`${HARBOR_LINES.first}..${HARBOR_LINES.late}`);
    expect(readCompare(value)).toEqual({ before: HARBOR_LINES.first, after: HARBOR_LINES.late });
    expect(compareValue(null)).toBe(COMPARE_OPEN);
    for (const none of [null, '', COMPARE_OPEN, 'a..', '..b', 'a..b..c', 'a b..c']) {
      expect(readCompare(none)).toBeNull();
    }
  });

  it('shows the pair named, else the selected line’s change, else the first', () => {
    const pair = { before: HARBOR_LINES.first, after: HARBOR_LINES.late };
    expect(pickChange(changes, pair, null)).toBe(0);
    // The pair wins over a selected line that is part of no change.
    expect(pickChange(changes, pair, HARBOR_LINES.unstamped)).toBe(0);
    // The selected line, as the line replaced or as its replacement.
    expect(pickChange(changes, null, HARBOR_LINES.first)).toBe(0);
    expect(pickChange(changes, null, HARBOR_LINES.late)).toBe(0);
    // A pair the note no longer holds falls back to the selection.
    expect(pickChange(changes, { before: 'gone', after: 'gone' }, HARBOR_LINES.late)).toBe(0);
    expect(pickChange(changes, null, HARBOR_LINES.unstamped)).toBe(-1);
    expect(pickChange(changes, null, null)).toBe(0);
    expect(pickChange([], pair, null)).toBe(-1);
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

describe('when a line was written down, against when it took effect', () => {
  it('calls the late correction backdated by 22 days', () => {
    expect(recording(late)).toEqual({
      kind: 'late',
      written: '2026-03-10',
      from: '2026-02-16',
      days: 22,
    });
    expect(recording(first)).toEqual({ kind: 'same', written: '2026-02-02' });
    expect(recordingText('replacement', late)).toBe(
      'The replacement took effect on 2026-02-16 and was written down on 2026-03-10, 22 days later.',
    );
    expect(recordingText('earlier line', first)).toBe(
      'The earlier line was written down on 2026-02-02, the day it took effect.',
    );
  });

  it('says a line written ahead of its effect was', () => {
    const ahead = { written: '2026-02-10', valid: { from: '2026-02-11' } };
    expect(recording(ahead)).toMatchObject({ kind: 'ahead', days: 1 });
    expect(recordingText('replacement', ahead)).toBe(
      'The replacement was written down on 2026-02-10, 1 day before it took effect on 2026-02-11.',
    );
  });

  it('never fills a missing stamp or a missing effective date from another date', () => {
    // A stamp and nothing else: the stamp is not when it applied.
    expect(recording(undated)).toEqual({ kind: 'stamped', written: '2026-02-05' });
    expect(recordingText('replacement', undated)).toBe(
      'The replacement was written down on 2026-02-05. It has no effective date, so nothing says from when it applies.',
    );
    // Dated, with no stamp: its dates are not when it was written.
    expect(unstamped.date).toBe('2026-02-02');
    expect(recording(unstamped)).toEqual({ kind: 'unknown' });
    expect(recordingText('replacement', unstamped)).toBe(
      'The replacement took effect on 2026-02-02. It has no stamp, so when it was written down is unknown.',
    );
    expect(recordingText('replacement', {})).toBe(
      'The replacement has no effective date and no stamp: when it applied and when it was written down are both unknown.',
    );
    // A start that is not a day is not counted from.
    expect(recording({ written: '2026-03-10', valid: { from: '2026-02' } })).toEqual({
      kind: 'stamped',
      written: '2026-03-10',
    });
    expect(
      recordingText('replacement', { written: '2026-03-10', valid: { from: '2026-02' } }),
    ).toBe('The replacement took effect on 2026-02 and was written down on 2026-03-10.');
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
    expect(writtenBy(late, '2026-02-20')).toBe('after');
    expect(writtenBy(first, '2026-02-20')).toBe('by');
    expect(writtenBy(late, '2026-03-10')).toBe('by');
    expect(writtenBy(unstamped, '2026-12-31')).toBe('unknown');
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
    expect(writtenText(late, '2026-02-20')).toBe('Not yet written on 2026-02-20');
    expect(writtenText(first, '2026-02-20')).toBe('Written by 2026-02-20');
    expect(writtenText(unstamped, '2026-02-20')).toBe(
      'No stamp: unknown whether written by 2026-02-20',
    );
  });

  it('warns only where a side applies on the day and was written after it', () => {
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
    ).toMatch(/18 days later\. The earlier line was written down later too, on 2026-02-25\.$/);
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

  it('shows a very long line whole, unmarked', () => {
    const long = Array.from({ length: 400 }, (_, i) => `w${String(i)}`).join(' ');
    expect(changedWords(long, 'short').before).toEqual([{ text: long, changed: false }]);
  });
});

describe('a cited source', () => {
  it('compares a title or a path without ./ and .md', () => {
    expect(barePath('./sources/call.md')).toBe('sources/call');
    expect(barePath('sources/call')).toBe('sources/call');
    expect(barePath(' Harbor call 2026-02-13 ')).toBe('Harbor call 2026-02-13');
  });
});
