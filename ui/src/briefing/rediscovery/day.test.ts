import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { agoText, anniversary, daysBetween, useLocalDay } from './day';

describe('the anniversary of a day', () => {
  it('is the same day of a later year, and of no other', () => {
    expect(anniversary('2025-12-10', '2026-12-10')).toEqual({ years: 1, leap: false });
    expect(anniversary('2019-12-10', '2026-12-10')).toEqual({ years: 7, leap: false });
    expect(anniversary('2025-12-10', '2026-12-09')).toBeUndefined();
    expect(anniversary('2025-12-10', '2026-12-11')).toBeUndefined();
    expect(anniversary('2025-12-10', '2025-12-10')).toBeUndefined();
    expect(anniversary('2026-12-10', '2025-12-10')).toBeUndefined();
  });

  it('keeps 29 February on the 28th only in a year without a 29th', () => {
    expect(anniversary('2024-02-29', '2028-02-29')).toEqual({ years: 4, leap: false });
    expect(anniversary('2024-02-29', '2028-02-28')).toBeUndefined();
    expect(anniversary('2024-02-29', '2027-02-28')).toEqual({ years: 3, leap: true });
    expect(anniversary('2024-02-29', '2027-03-01')).toBeUndefined();
    // 2100 is no leap year.
    expect(anniversary('2096-02-29', '2100-02-28')).toEqual({ years: 4, leap: true });
    // A line of the 28th keeps the 28th in every year.
    expect(anniversary('2023-02-28', '2028-02-28')).toEqual({ years: 5, leap: false });
    expect(anniversary('2023-02-28', '2028-02-29')).toBeUndefined();
  });

  it('is not guessed from a month or a year', () => {
    expect(anniversary('2025-12', '2026-12-10')).toBeUndefined();
    expect(anniversary('2025', '2026-12-10')).toBeUndefined();
  });
});

describe('how long ago', () => {
  it('counts calendar days, across a clock change', () => {
    expect(daysBetween('2026-03-28', '2026-03-30')).toBe(2);
    expect(daysBetween('2024-02-28', '2024-03-01')).toBe(2);
    expect(daysBetween('2026-03-30', '2026-03-28')).toBe(-2);
  });

  it('is in whole units, never rounded up', () => {
    expect(agoText('2026-11-01', '2026-12-10')).toBe('39 days ago');
    expect(agoText('2026-10-11', '2026-12-10')).toBe('60 days ago');
    expect(agoText('2026-10-10', '2026-12-10')).toBe('2 months ago');
    expect(agoText('2025-12-11', '2026-12-10')).toBe('11 months ago');
    expect(agoText('2025-12-10', '2026-12-10')).toBe('1 year ago');
    expect(agoText('2024-02-29', '2027-02-28')).toBe('3 years ago');
    expect(agoText('2026-08', '2026-12-10')).toBe('at least 3 months ago');
  });
});

describe('the reader’s day', () => {
  beforeEach(() => {
    vi.stubEnv('TZ', 'Europe/Paris');
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllEnvs();
  });

  it('moves on at midnight while the page is open', () => {
    vi.setSystemTime(new Date('2026-12-10T22:59:30Z'));
    const { result } = renderHook(() => useLocalDay());
    expect(result.current).toBe('2026-12-10');
    act(() => void vi.advanceTimersByTime(29_000));
    expect(result.current).toBe('2026-12-10');
    act(() => void vi.advanceTimersByTime(1_000));
    expect(result.current).toBe('2026-12-11');
    // And at the next one: the clock is watched again.
    act(() => void vi.advanceTimersByTime(24 * 3_600_000));
    expect(result.current).toBe('2026-12-12');
  });

  it('moves on at midnight on a day of 23 hours', () => {
    vi.setSystemTime(new Date('2027-03-28T21:59:59Z'));
    const { result } = renderHook(() => useLocalDay());
    expect(result.current).toBe('2027-03-28');
    act(() => void vi.advanceTimersByTime(1_000));
    expect(result.current).toBe('2027-03-29');
  });

  it('follows the reader to another time zone, back a day too', () => {
    vi.setSystemTime(new Date('2026-12-10T23:30:00Z'));
    const { result } = renderHook(() => useLocalDay());
    expect(result.current).toBe('2026-12-11');
    vi.stubEnv('TZ', 'America/Los_Angeles');
    act(() => void vi.advanceTimersByTime(5 * 60_000));
    expect(result.current).toBe('2026-12-10');
  });

  it('moves on at the midnight of the time zone the page is shown again in', () => {
    // 22:58 in London, more than five minutes before midnight, is 23:58 in Paris.
    vi.stubEnv('TZ', 'Europe/London');
    vi.setSystemTime(new Date('2026-12-10T22:58:00Z'));
    const { result } = renderHook(() => useLocalDay());
    vi.stubEnv('TZ', 'Europe/Paris');
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    expect(result.current).toBe('2026-12-10');
    act(() => void vi.advanceTimersByTime(2 * 60_000 - 1));
    expect(result.current).toBe('2026-12-10');
    act(() => void vi.advanceTimersByTime(1));
    expect(result.current).toBe('2026-12-11');
  });

  it('looks at the clock when the page is shown again, and stops when it goes', () => {
    vi.setSystemTime(new Date('2026-12-10T10:00:00Z'));
    const { result, unmount } = renderHook(() => useLocalDay());
    // A laptop that slept: the clock moved and no timer ran.
    vi.setSystemTime(new Date('2026-12-12T10:00:00Z'));
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    expect(result.current).toBe('2026-12-12');
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
