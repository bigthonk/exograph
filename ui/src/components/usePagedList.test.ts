import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import { usePagedList, type FetchPage, type ListPage } from './usePagedList';

interface Call {
  page: { cursor?: string; limit?: number };
  signal: AbortSignal;
  resolve: (page: ListPage<number>) => void;
  reject: (error: unknown) => void;
}

/** A fetch whose answers the test gives by hand, in order. */
function manual() {
  const calls: Call[] = [];
  const fetch: FetchPage<{ q: string }, number> = (_query, page, signal) =>
    new Promise((resolve, reject) => {
      calls.push({ page, signal, resolve, reject });
    });
  return { calls, fetch };
}

const range = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => from + i);
const QUERY = { q: 'all' };

describe('usePagedList', () => {
  it('pages with More, and starts over when the cursor expired', async () => {
    const { calls, fetch } = manual();
    const { result } = renderHook(() => usePagedList(QUERY, fetch));
    expect(result.current.loading).toBe(true);
    await act(async () => {
      calls[0]?.resolve({ items: [1, 2], more: true, cursor: 'c1' });
      await Promise.resolve();
    });
    expect(result.current.items).toEqual([1, 2]);
    act(() => {
      result.current.loadMore();
    });
    expect(result.current.loadingMore).toBe(true);
    expect(calls[1]?.page).toEqual({ cursor: 'c1' });
    await act(async () => {
      calls[1]?.reject(new ApiError(400, 'cursor_expired', 'expired'));
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(calls).toHaveLength(3);
    });
    expect(calls[2]?.page).toEqual({});
    await act(async () => {
      calls[2]?.resolve({ items: [1, 2], more: true, cursor: 'c2' });
      await Promise.resolve();
    });
    expect(result.current.restarted).toBe(true);
    expect(result.current.items).toEqual([1, 2]);
  });

  it('does not let a refresh cut More short', async () => {
    const { calls, fetch } = manual();
    const { result } = renderHook(() => usePagedList(QUERY, fetch));
    await act(async () => {
      calls[0]?.resolve({ items: [1, 2], more: true, cursor: 'c1' });
      await Promise.resolve();
    });
    act(() => {
      result.current.loadMore();
    });
    act(() => {
      result.current.refresh();
    });
    expect(calls).toHaveLength(2);
    expect(calls[1]?.signal.aborted).toBe(false);
    await act(async () => {
      calls[1]?.resolve({ items: [3, 4], more: false });
      await Promise.resolve();
    });
    expect(result.current.items).toEqual([1, 2, 3, 4]);
    act(() => {
      result.current.refresh();
    });
    expect(calls[2]?.page).toEqual({ limit: 4 });
  });

  it('lets a slow refresh finish instead of starting another over it', async () => {
    const { calls, fetch } = manual();
    const { result } = renderHook(() => usePagedList(QUERY, fetch));
    await act(async () => {
      calls[0]?.resolve({ items: [1, 2], more: false });
      await Promise.resolve();
    });
    act(() => {
      result.current.refresh();
    });
    act(() => {
      result.current.refresh();
    });
    expect(calls).toHaveLength(2);
    await act(async () => {
      calls[1]?.resolve({ items: [2], more: false });
      await Promise.resolve();
    });
    expect(calls[1]?.signal.aborted).toBe(false);
    expect(result.current.items).toEqual([2]);
  });

  it('drops the old tail when the refreshed listing is shorter than the limit', async () => {
    const { calls, fetch } = manual();
    const { result } = renderHook(() => usePagedList(QUERY, fetch, { maxLimit: 3 }));
    await act(async () => {
      calls[0]?.resolve({ items: range(0, 3), more: true, cursor: 'c1' });
      await Promise.resolve();
    });
    act(() => {
      result.current.loadMore();
    });
    await act(async () => {
      calls[1]?.resolve({ items: range(3, 6), more: false });
      await Promise.resolve();
    });
    act(() => {
      result.current.refresh();
    });
    await act(async () => {
      calls[2]?.resolve({ items: [4, 5], more: false });
      await Promise.resolve();
    });
    expect(result.current.items).toEqual([4, 5]);
    expect(result.current.more).toBe(false);
  });

  it('keeps the rows beyond the refresh limit, without showing one twice', async () => {
    const { calls, fetch } = manual();
    const { result } = renderHook(() => usePagedList(QUERY, fetch, { maxLimit: 3 }));
    await act(async () => {
      calls[0]?.resolve({ items: range(0, 3), more: true, cursor: 'c1' });
      await Promise.resolve();
    });
    act(() => {
      result.current.loadMore();
    });
    await act(async () => {
      calls[1]?.resolve({ items: range(3, 6), more: true, cursor: 'c2' });
      await Promise.resolve();
    });
    act(() => {
      result.current.refresh();
    });
    expect(calls[2]?.page).toEqual({ limit: 3 });
    // Row 0 was dealt with, so row 3 moved up into the head.
    await act(async () => {
      calls[2]?.resolve({ items: [1, 2, 3], more: true, cursor: 'fresh' });
      await Promise.resolve();
    });
    expect(result.current.items).toEqual([1, 2, 3, 4, 5]);
    expect(result.current.more).toBe(true);
    act(() => {
      result.current.loadMore();
    });
    expect(calls[3]?.page).toEqual({ cursor: 'c2' });
  });
});
