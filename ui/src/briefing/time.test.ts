import { describe, expect, it } from 'vitest';

import type { ObsLine } from '../api/generated';
import { DESK, HARBOR, LINE, REFUNDS, SHIPPING, VAULT, WINDOW } from './testing';
import {
  addDays,
  appliesText,
  changeDay,
  changeKind,
  changeText,
  daysOf,
  isDay,
  place,
  phaseOf,
  unplaced,
  unplacedWhy,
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

  it('calls a line replaced in the window replaced, not ended', () => {
    const replaced = {
      written: '2026-01-05',
      valid: { from: '2026-01-05', to: '2026-03-10' },
      superseded_by: [{ vault: VAULT, note: REFUNDS, checksum: 'sha256:0', line_id: 'abc' }],
    };
    expect(changeKind(replaced, WINDOW)).toBe('replaced');
    expect(changeText('replaced', replaced, WINDOW)).toBe(
      'It stopped applying on 2026-03-10, and a line replaces it. That line is not among the changes listed here. It was written down on 2026-01-05.',
    );
    // Replaced before the window: old news.
    const before = { ...replaced, valid: { from: '2026-01-05', to: '2026-02-10' } };
    expect(changeKind(before, WINDOW)).toBeUndefined();
  });

  it('does not call a stamp earlier when it names only the month the window is in', () => {
    const coarse = { written: '2026-03', valid: { from: '2026-03-11' } };
    expect(changeKind(coarse, WINDOW)).toBe('effective');
    expect(changeText('effective', coarse, WINDOW)).toBe(
      'In effect from today. Its stamp, 2026-03, does not say to the day when it was written down.',
    );
    const earlier = { written: '2026-02', valid: { from: '2026-03-11' } };
    expect(changeText('effective', earlier, WINDOW)).toBe(
      'In effect from today. It was written down earlier, on 2026-02.',
    );
  });

  it('counts a line whose stamp is a month around the window, and says why', () => {
    const window = { since: '2026-02-27', today: '2026-03-02' };
    expect(unplacedWhy({ written: '2026-02' }, window)).toBe('stamped 2026-02, which is not a day');
    expect(unplacedWhy({}, window)).toBe('no stamp');
    // A month wholly before the window is placed: old.
    expect(unplacedWhy({ written: '2026-01' }, window)).toBeUndefined();
    // The effective range is always days (the server answers `@effective:2026-03` as
    // 2026-03-01), so it places a line whatever its stamp.
    const march = { written: '2026-02', valid: { from: '2026-03-01' } };
    expect(changeKind(march, window)).toBe('effective');
    expect(unplaced(march, window)).toBe(false);
  });

  it('rests on the server answering an effective month as its first day', () => {
    // Two facts of the desk note, as the server answered them. If this changes, the
    // capture check fails first, and `place` would need the care for an effective range
    // that it takes for a stamp.
    const desk = HARBOR.reads[`${VAULT}\n${DESK}`]?.lines ?? [];
    // `@effective:2026-02 ... (2026-01)`: the start is the month's first day, not the
    // observation date.
    const phones = desk.find((l) => l.date === '2026-01');
    expect(phones?.valid).toEqual({ from: '2026-02-01' });
    // `... (2026-02)` with no `@effective`: the observation month stands in, as a day too.
    const floor = desk.find((l) => l.date === '2026-02');
    expect(floor?.valid).toEqual({ from: '2026-02-01' });
  });

  it("rests on the server keeping a line's own end when a replacement starts before it", () => {
    // `@effective[2026-02-02, 2026-03-01)` in the desk note, replaced by a line in effect
    // from 10 February: the answer still says "until 1 March". So the end of a replaced
    // line is not `valid.to` alone, and digest.ts takes the replacement's start with it.
    const desk = HARBOR.reads[`${VAULT}\n${DESK}`]?.lines ?? [];
    const old = desk.find((l) => l.valid?.to === '2026-03-01');
    const by = desk.find((l) => l.loc.line_id === old?.superseded_by?.[0]?.line_id);
    expect(old?.valid).toEqual({ from: '2026-02-02', to: '2026-03-01' });
    expect(by?.valid).toEqual({ from: '2026-02-10' });
  });

  it('says that a line no longer applies, whichever date put it in the window', () => {
    const by = [{ vault: VAULT, note: 'ops/labels.md', checksum: 'sha256:0', line_id: 'abc' }];
    // Written down and in effect yesterday, replaced today: not "new".
    const brief = { written: '2026-03-10', valid: { from: '2026-03-10', to: '2026-03-11' } };
    expect(changeKind({ ...brief, superseded_by: by }, WINDOW)).toBe('replaced');
    expect(changeKind(brief, WINDOW)).toBe('ended');
    // In effect from the 9th, written down on the 2nd, replaced on the 10th: not "now in effect".
    const short = { written: '2026-03-02', valid: { from: '2026-03-09', to: '2026-03-10' } };
    expect(changeKind({ ...short, superseded_by: by }, WINDOW)).toBe('replaced');
    // Written down late about a range that ended long ago.
    const past = { written: '2026-03-10', valid: { from: '2026-01-05', to: '2026-02-01' } };
    expect(changeKind(past, WINDOW)).toBe('ended');
    // An end that is still to come changes nothing yet.
    const coming = { written: '2026-03-10', valid: { from: '2026-03-10', to: '2026-03-20' } };
    expect(changeKind({ ...coming, superseded_by: by }, WINDOW)).toBe('new');
  });

  it('says where a line is in its own life, whatever the window', () => {
    expect(phaseOf({ valid: { from: '2026-04-01' } }, '2026-03-11')).toBe('scheduled');
    expect(phaseOf({ valid: { from: '2026-04-01' } }, '2026-04-01')).toBe('current');
    expect(phaseOf({ valid: { from: '2026-02-02' } }, '2026-03-11')).toBe('current');
    expect(phaseOf({}, '2026-03-11')).toBe('current');
    // The end is exclusive: on that day the line no longer applies.
    expect(phaseOf({ valid: { from: '2026-02-02', to: '2026-03-11' } }, '2026-03-11')).toBe(
      'ended',
    );
    expect(phaseOf({ valid: { from: '2026-02-02', to: '2026-03-12' } }, '2026-03-11')).toBe(
      'current',
    );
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
