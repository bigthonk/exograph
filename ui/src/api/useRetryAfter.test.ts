import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './client';
import { useRetryAfter } from './useRetryAfter';

const limited = (seconds?: number, status = 429) =>
  new ApiError(status, 'refused', 'Too many requests.', undefined, undefined, seconds);

describe('useRetryAfter', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('counts the server’s wait down once a second to 0, and stops there', () => {
    const error = limited(3);
    const { result } = renderHook(() => useRetryAfter(error));
    expect(result.current).toEqual({ total: 3, wait: 3 });
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(result.current.wait).toBe(2);
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(result.current).toEqual({ total: 3, wait: 0 });
    expect(vi.getTimerCount()).toBe(0);
  });

  it('starts over for a new error', () => {
    const initialProps: { error: ApiError | undefined } = { error: limited(5) };
    const { result, rerender } = renderHook(({ error }) => useRetryAfter(error), {
      initialProps,
    });
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(result.current.wait).toBe(2);
    rerender({ error: limited(10, 503) });
    expect(result.current).toEqual({ total: 10, wait: 10 });
    rerender({ error: undefined });
    expect(result.current).toEqual({ total: undefined, wait: 0 });
  });

  it('waits 0 when the server gave no wait, or for any other error', () => {
    for (const error of [
      limited(),
      new ApiError(403, 'refused', 'No.', undefined, undefined, 30),
      new Error('boom'),
      undefined,
    ]) {
      const { result } = renderHook(() => useRetryAfter(error));
      act(() => {
        vi.advanceTimersByTime(2000);
      });
      expect(result.current.wait).toBe(0);
    }
  });
});
