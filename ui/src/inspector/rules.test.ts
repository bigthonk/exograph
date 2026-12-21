import { describe, expect, it } from 'vitest';

import { LINES } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { REASON_AS_OF, REASON_READ_ONLY, isSinglePerson, writeGate } from './gate';
import { noteTicks, tickIndex } from './ticks';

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
});
