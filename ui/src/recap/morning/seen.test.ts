import { renderHook, act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Visit } from '../window';
import { SEEN_KEY, forgetSeen, markSeen, parseVisit, readSeen, resetSeen, useSeen } from './seen';

const visit = (at: number): Visit => ({
  viewer: 'root and alice',
  vaults: ['team/harbor'],
  at,
  notes: ['berths.md'],
  links: [],
  seen: [['w1', { vault: 'team/harbor', at }]],
});

beforeEach(resetSeen);
afterEach(() => {
  vi.restoreAllMocks();
});

describe('the last recap marked as seen', () => {
  it('is kept whole for its own viewer, across a reload, until it is forgotten', () => {
    markSeen('alice', visit(10));
    resetSeen();
    expect(readSeen('alice')).toEqual(visit(10));
    expect(readSeen('bea')).toBeNull();
    markSeen('bea', visit(20));
    forgetSeen('alice');
    expect(readSeen('alice')).toBeNull();
    expect(readSeen('bea')?.at).toBe(20);
  });

  it('never goes back to an earlier recap, such as one left open in another tab', () => {
    markSeen('alice', visit(20));
    markSeen('alice', visit(10));
    expect(readSeen('alice')?.at).toBe(20);
  });

  it('is the whole of it or nothing', () => {
    expect(parseVisit(JSON.stringify(visit(10)))).toEqual(visit(10));
    const short: Partial<Visit> = visit(10);
    delete (short as { notes?: unknown }).notes;
    for (const broken of [
      '{',
      'null',
      '[]',
      JSON.stringify(short),
      JSON.stringify({ ...visit(10), at: '10' }),
      JSON.stringify({ ...visit(10), links: [1] }),
      JSON.stringify({ ...visit(10), seen: [['w1', { vault: 'team/harbor' }]] }),
    ]) {
      expect(parseVisit(broken), broken).toBeNull();
    }
  });

  it('lasts as long as the page when the browser refuses it, and says so', () => {
    markSeen('alice', visit(10));
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    const { result } = renderHook(() => useSeen('alice'));
    expect(result.current).toEqual({ until: 10, kept: true });
    act(() => {
      markSeen('alice', visit(20));
    });
    expect(result.current).toEqual({ until: 20, kept: false });
    // Another tab, with room again, stores a later one: that one does last.
    vi.restoreAllMocks();
    act(() => {
      window.localStorage.setItem(`${SEEN_KEY}:alice`, JSON.stringify(visit(30)));
      window.dispatchEvent(new StorageEvent('storage', { key: `${SEEN_KEY}:alice` }));
    });
    expect(result.current).toEqual({ until: 30, kept: true });
  });

  it('follows what another tab marks or forgets', () => {
    const { result } = renderHook(() => useSeen('alice'));
    const fromAnotherTab = (value: string | null) => {
      act(() => {
        if (value === null) window.localStorage.removeItem(`${SEEN_KEY}:alice`);
        else window.localStorage.setItem(`${SEEN_KEY}:alice`, value);
        window.dispatchEvent(new StorageEvent('storage', { key: `${SEEN_KEY}:alice` }));
      });
    };
    fromAnotherTab(JSON.stringify(visit(30)));
    expect(result.current.until).toBe(30);
    fromAnotherTab(null);
    expect(result.current.until).toBeNull();
  });
});
