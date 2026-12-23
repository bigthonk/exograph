import { describe, expect, it } from 'vitest';

import type { ObsLine } from '../api/generated';
import { HARBOR, LINE, REFUNDS, SHIPPING, VAULT, WINDOW } from './testing';
import {
  addDays,
  appliesText,
  changeDay,
  changeKind,
  changeText,
  daysOf,
  isDay,
  place,
  unplaced,
} from './time';

function line(note: string, id: string): ObsLine {
  const found = HARBOR.reads[`${VAULT}\n${note}`]?.lines?.find((l) => l.loc.line_id === id);
  if (!found) throw new Error(`no line ${id} in ${note}`);
  return found;
}

describe('days', () => {
  it('knows a day from what is not one', () => {
    expect(isDay('2026-03-11')).toBe(true);
    expect(isDay('2026-02-30')).toBe(false);
    expect(isDay('2026-03')).toBe(false);
    expect(isDay('yesterday')).toBe(false);
  });

  it('counts days across a month and a year', () => {
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28');
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01');
  });

  it('reads a month or a year as all of its days', () => {
    expect(daysOf('2026-03-10')).toEqual({ first: '2026-03-10', last: '2026-03-10' });
    expect(daysOf('2026-02')).toEqual({ first: '2026-02-01', last: '2026-02-28' });
    expect(daysOf('2024-02')).toEqual({ first: '2024-02-01', last: '2024-02-29' });
    expect(daysOf('2026')).toEqual({ first: '2026-01-01', last: '2026-12-31' });
    expect(daysOf('2026-13')).toBeUndefined();
  });

  it('places a date in the window, both ends included', () => {
    expect(place('2026-03-08', WINDOW)).toBe('before');
    expect(place('2026-03-09', WINDOW)).toBe('within');
    expect(place('2026-03-11', WINDOW)).toBe('within');
    expect(place('2026-03-12', WINDOW)).toBe('after');
    expect(place(undefined, WINDOW)).toBe('unknown');
  });

  it('claims nothing for a month that straddles the start of the window', () => {
    expect(place('2026-03', WINDOW)).toBe('unknown');
    expect(place('2026-02', WINDOW)).toBe('before');
    expect(place('2026-04', WINDOW)).toBe('after');
    expect(place('2026-03', { since: '2026-03-01', today: '2026-03-31' })).toBe('within');
  });
});

describe('why a line is in the window', () => {
  it('tells an observation added late from a change effective today', () => {
    // Written down on 10 March; it has applied since 16 February.
    const late = line(REFUNDS, LINE.late);
    expect(late.written).toBe('2026-03-10');
    expect(late.valid).toEqual({ from: '2026-02-16' });
    expect(changeKind(late, WINDOW)).toBe('late');
    // Written down on 2 March, before the window; it applies from today.
    const today = line(SHIPPING, LINE.today);
    expect(today.written).toBe('2026-03-02');
    expect(today.valid).toEqual({ from: '2026-03-11' });
    expect(changeKind(today, WINDOW)).toBe('effective');
  });

  it('names both times in the sentence of each', () => {
    const late = changeText('late', line(REFUNDS, LINE.late), WINDOW);
    expect(late).toBe(
      'Added late: it has applied since 2026-02-16, and was written down on 2026-03-10. It is not a change that starts now.',
    );
    const today = changeText('effective', line(SHIPPING, LINE.today), WINDOW);
    expect(today).toBe('In effect from today. It was written down earlier, on 2026-03-02.');
  });

  it('says that a line written down now starts later', () => {
    const scheduled = line(SHIPPING, LINE.scheduled);
    expect(changeKind(scheduled, WINDOW)).toBe('scheduled');
    expect(changeText('scheduled', scheduled, WINDOW)).toBe(
      'Not in effect yet: it starts on 2026-04-01. It was written down on 2026-03-10.',
    );
  });

  it('leaves an old line out, whichever of its dates is missing', () => {
    // Replaced, and both of its dates are before the window.
    expect(changeKind(line(REFUNDS, LINE.first), WINDOW)).toBeUndefined();
    // Written down on 5 February, with no effective date: old by write time.
    const undated = line(REFUNDS, LINE.undated);
    expect(undated.valid).toBeUndefined();
    expect(changeKind(undated, WINDOW)).toBeUndefined();
    expect(unplaced(undated, WINDOW)).toBe(false);
  });

  it('does not place a line with no stamp, and does not fill the date in', () => {
    const unstamped = line(REFUNDS, LINE.unstamped);
    expect(unstamped.written).toBeUndefined();
    expect(unstamped.valid).toEqual({ from: '2026-02-02' });
    expect(changeKind(unstamped, WINDOW)).toBeUndefined();
    expect(unplaced(unstamped, WINDOW)).toBe(true);
  });

  it('does not say a line has no effective date when its date is only coarse', () => {
    const coarse = { written: '2026-03-10', valid: { from: '2026-03' } };
    expect(changeKind(coarse, WINDOW)).toBe('recorded');
    expect(changeText('recorded', coarse, WINDOW)).toBe(
      'It was written down on 2026-03-10. It applies from 2026-03, which does not say to the day whether that is in this window.',
    );
    // A month wholly before the window is a date that can be placed.
    expect(changeKind({ written: '2026-03-10', valid: { from: '2026-02' } }, WINDOW)).toBe('late');
    expect(changeText('recorded', { written: '2026-03-10' }, WINDOW)).toBe(
      'It was written down on 2026-03-10. No date says when it applies.',
    );
  });

  it('covers every combination of the two times', () => {
    const at = (written: string | undefined, from?: string, to?: string) =>
      changeKind(
        {
          ...(written === undefined ? {} : { written }),
          ...(from === undefined ? {} : { valid: { from, ...(to ? { to } : {}) } }),
        },
        WINDOW,
      );
    expect(at('2026-03-10', '2026-03-10')).toBe('new');
    expect(at('2026-03-10', '2026-02-01')).toBe('late');
    expect(at('2026-03-10', '2026-05-01')).toBe('scheduled');
    expect(at('2026-03-10')).toBe('recorded');
    expect(at('2026-01-05', '2026-03-09')).toBe('effective');
    expect(at(undefined, '2026-03-09')).toBe('effective');
    expect(at('2026-01-05', '2026-01-05', '2026-03-10')).toBe('ended');
    expect(at('2026-01-05', '2026-01-05', '2026-02-10')).toBeUndefined();
    expect(at('2026-01-05', '2026-01-05')).toBeUndefined();
    expect(at(undefined)).toBeUndefined();
  });

  it('does not call a replaced line ended: its replacement tells the change', () => {
    const replaced = {
      written: '2026-01-05',
      valid: { from: '2026-01-05', to: '2026-03-10' },
      superseded_by: [{ vault: VAULT, note: REFUNDS, checksum: 'sha256:0', line_id: 'abc' }],
    };
    expect(changeKind(replaced, WINDOW)).toBeUndefined();
  });

  it('says so when nothing records the write time of a line now in effect', () => {
    const text = changeText('effective', { valid: { from: '2026-03-10' } }, WINDOW);
    expect(text).toBe('In effect since 2026-03-10. Nothing says when it was written down.');
  });

  it('orders by the latest day of the line that falls in the window', () => {
    expect(changeDay(line(REFUNDS, LINE.late), WINDOW)).toBe('2026-03-10');
    expect(changeDay(line(SHIPPING, LINE.today), WINDOW)).toBe('2026-03-11');
    expect(changeDay(line(SHIPPING, LINE.scheduled), WINDOW)).toBe('2026-03-10');
  });

  it('words the days a line applies on, or that none is given', () => {
    expect(appliesText(line(REFUNDS, LINE.first))).toBe('from 2026-02-02 until 2026-02-16');
    expect(appliesText(line(REFUNDS, LINE.late))).toBe('from 2026-02-16');
    expect(appliesText(line(REFUNDS, LINE.undated))).toBe('no date says');
  });
});
