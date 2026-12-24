import { describe, expect, it } from 'vitest';

import { LINES } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { REASON_AS_OF, REASON_READ_ONLY, REASON_SOURCE, isSinglePerson, writeGate } from './gate';
import { dayOf, isAsOf, noteTicks, tickIndex } from './ticks';

const person = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' as const },
};

describe('when the inspector offers a write (spec 1, 8.3, 17)', () => {
  it('writes only for one person writing as themselves', () => {
    expect(isSinglePerson(person)).toBe(true);
    expect(isSinglePerson({ ...person, caller: { ...person.caller, chain: [] } })).toBe(true);
    expect(
      isSinglePerson({
        ...person,
        caller: {
          actor: 'agent:bot',
          chain: ['person:ada', 'agent:bot'],
          identity_trust: 'credential',
        },
      }),
    ).toBe(false);
    expect(
      isSinglePerson({
        ...person,
        caller: { actor: 'agent:bot', chain: ['agent:bot'], identity_trust: 'credential' },
      }),
    ).toBe(false);
    expect(
      isSinglePerson({
        ...person,
        caller: { actor: 'person:ada', chain: ['person:bo'], identity_trust: 'credential' },
      }),
    ).toBe(false);
  });

  it('is open at Now in a writable vault, and says why not otherwise', () => {
    expect(writeGate(person, 'eng', undefined)).toEqual({ open: true });
    expect(writeGate(person, 'eng', '2026-01-01')).toEqual({
      open: false,
      hidden: false,
      reason: REASON_AS_OF,
    });
    expect(writeGate(person, 'shared', undefined)).toEqual({
      open: false,
      hidden: false,
      reason: REASON_READ_ONLY,
    });
    expect(writeGate(person, undefined, undefined)).toEqual({
      open: false,
      hidden: false,
      reason: REASON_READ_ONLY,
    });
    expect(
      writeGate(
        {
          ...person,
          caller: { actor: 'agent:bot', chain: ['agent:bot'], identity_trust: 'credential' },
        },
        'eng',
        undefined,
      ),
    ).toEqual({ open: false, hidden: true });
  });
});

describe('a source', () => {
  const closed = (reason: string) => ({ open: false, hidden: false, reason });

  it('is never written to, on any day, and an ordinary note is', () => {
    const source = 'sources/mynotes/garden.md';
    expect(writeGate(person, 'eng', undefined, source)).toEqual(closed(REASON_SOURCE));
    expect(writeGate(person, 'eng', '2026-01-01', source)).toEqual(closed(REASON_SOURCE));
    for (const note of ['garden.md', 'notes/sources/garden.md', 'sources.md']) {
      expect(writeGate(person, 'eng', undefined, note)).toEqual({ open: true });
    }
  });

  it('is not said to be the reason in a vault with nowhere else to write', () => {
    expect(writeGate(person, 'shared', undefined, 'sources/a.md')).toEqual(
      closed(REASON_READ_ONLY),
    );
  });
});

describe('the time-travel ticks', () => {
  it('are the distinct day dates of the note, oldest first', () => {
    expect(noteTicks(LINES)).toEqual(['2026-11-01', '2026-11-20', '2026-11-28']);
  });

  it('place a date at the tick at or before it, and Now past the last', () => {
    const ticks = ['2026-01-01', '2026-02-01', '2026-03-01'];
    expect(tickIndex(ticks, undefined)).toBe(3);
    expect(tickIndex(ticks, '2026-02-15')).toBe(1);
    expect(tickIndex(ticks, '2026-03-01T10:00:00Z')).toBe(2);
    expect(tickIndex(ticks, '2025-01-01')).toBe(0);
  });

  it('name a year or a month date by its first day', () => {
    expect(dayOf('2026')).toBe('2026-01-01');
    expect(dayOf('2026-06')).toBe('2026-06-01');
    expect(dayOf('2026-06-10')).toBe('2026-06-10');
    expect(dayOf('2026-13')).toBeUndefined();
    const line = LINES[0];
    if (!line) throw new Error('no line');
    expect(
      noteTicks([{ ...line, date: '2025', valid: { from: '2026-06', to: '2026-07-27' } }]),
    ).toEqual(['2025-01-01', '2026-06-01', '2026-07-27']);
  });
});

describe('the as_of the inspector takes (spec 2)', () => {
  it('is a real day or an RFC 3339 time, nothing else', () => {
    expect(isAsOf('2026-11-15')).toBe(true);
    expect(isAsOf('2026-11-15T09:30:00Z')).toBe(true);
    expect(isAsOf('2026-11-15T09:30:00.250+02:00')).toBe(true);
    expect(isAsOf('2026-02-30')).toBe(false);
    expect(isAsOf('2026-11')).toBe(false);
    expect(isAsOf('main')).toBe(false);
    expect(isAsOf('a1b2c3d')).toBe(false);
    expect(isAsOf('2026-11-15 09:30')).toBe(false);
  });
});
