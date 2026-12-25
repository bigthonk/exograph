import { describe, expect, it } from 'vitest';

import { callsFrom, writesFrom } from './feeds';
import { BERTH, S1, UNTIL, readCall, written } from './fixture';

const OLD = readCall(1, 'a.md', { t: '2026-03-08T08:00:00.000Z' });
const NEW = readCall(2, 'b.md', { t: '2026-03-08T09:00:00.000Z' });

describe('callsFrom', () => {
  it('covers the time from the oldest call it holds, each call once', () => {
    const feed = callsFrom([{ events: [NEW, OLD] }, { events: [OLD] }], UNTIL);
    expect(feed).toEqual({
      state: 'read',
      records: [OLD, NEW],
      since: OLD.t,
      until: UNTIL,
      gaps: [],
    });
  });

  it('says when older pages were left, and knows nothing without a call', () => {
    expect(callsFrom([{ events: [NEW], older: 'x-2' }], UNTIL)).toMatchObject({ gaps: ['more'] });
    expect(callsFrom([{ events: [] }], UNTIL)).toEqual({ state: 'unread', why: 'not-asked' });
  });

  it('forgets the pages of an event file that is gone', () => {
    const fresh = readCall(1, 'c.md');
    const feed = callsFrom(
      [
        { events: [NEW, OLD], older: 'x-1' },
        { events: [fresh], reset: true },
      ],
      UNTIL,
    );
    expect(feed).toMatchObject({ records: [fresh] });
  });
});

describe('writesFrom', () => {
  const { write } = written(BERTH, `${S1}.1`, '2026-03-04T09:00:00Z');
  const asked = { since: '2026-03-02', until: '2026-03-08' };

  it('reads days from their start to their end, and each write once', () => {
    const pages = [
      { writes: [write], more: true, cursor: 'c' },
      { writes: [write], more: false },
    ];
    expect(writesFrom(pages, asked)).toEqual({
      state: 'read',
      records: [write],
      since: '2026-03-02T00:00:00Z',
      until: '2026-03-08T23:59:59.999Z',
      gaps: [],
    });
  });

  it('says what is missing', () => {
    expect(writesFrom([{ writes: [write], more: true, cut: true }], asked)).toMatchObject({
      gaps: ['more', 'cut'],
    });
    expect(writesFrom([], asked)).toEqual({ state: 'unread', why: 'not-asked' });
  });
});
