import { describe, expect, it } from 'vitest';

import { before, cutoff, whenOfCall, whenOfSecond, whenOfStamp } from './when';

const at = (t: string, seq = 1, session = 's') => whenOfCall({ t, ms: 0, session, seq });

describe('when', () => {
  it('holds a stamp to its day in every time zone', () => {
    const stamp = whenOfStamp('2026-12-02');
    expect(before(at('2026-12-01T09:59:59.999Z'), stamp)).toBe(true);
    expect(before(at('2026-12-01T10:00:00.000Z'), stamp)).toBe(false);
    expect(before(stamp, at('2026-12-03T12:00:00.000Z'))).toBe(true);
    expect(before(stamp, at('2026-12-03T11:59:59.999Z'))).toBe(false);
    expect(before(stamp, whenOfStamp('2026-12-03'))).toBe(false);
  });

  it('holds a month and a year to their last day', () => {
    expect(whenOfStamp('2026-02')?.days).toEqual(['2026-02-01', '2026-02-28']);
    expect(whenOfStamp('2026')?.days).toEqual(['2026-01-01', '2026-12-31']);
    expect(cutoff('2026-02-28')(whenOfStamp('2026-02') ?? { from: 0, to: 0 })).toBe('yes');
    expect(cutoff('2026-02-27')(whenOfStamp('2026-02') ?? { from: 0, to: 0 })).toBe('unclear');
    expect(cutoff('2026-01-31')(whenOfStamp('2026-02') ?? { from: 0, to: 0 })).toBe('no');
  });

  it('gives nothing for a text that is no time', () => {
    expect([whenOfStamp('2026-02-30'), whenOfSecond('soon'), at('soon')]).toEqual([
      undefined,
      undefined,
      undefined,
    ]);
    expect(before(undefined, at('2026-12-01T10:00:00.000Z'))).toBe(false);
  });

  it('orders two calls of one millisecond by the trace, and only in one session', () => {
    const t = '2026-12-01T10:00:00.000Z';
    expect(before(at(t, 1), at(t, 2))).toBe(true);
    expect(before(at(t, 2), at(t, 1))).toBe(false);
    expect(before(at(t, 1), at(t, 2, 'other'))).toBe(false);
  });

  it('takes a call to have begun before it finished', () => {
    const call = whenOfCall({ t: '2026-12-01T10:00:00.500Z', ms: 40, session: 's', seq: 2 });
    expect(before(at('2026-12-01T10:00:00.459Z'), call)).toBe(true);
    expect(before(at('2026-12-01T10:00:00.470Z'), call)).toBe(false);
  });
});
