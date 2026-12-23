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

  describe('a quiet refresh, for a memory that changed under the page', () => {
    async function shown() {
      const { calls, fetch } = manual();
      const hook = renderHook(() => usePagedList(QUERY, fetch));
      await act(async () => {
        calls[0]?.resolve({ items: [1, 2], more: false, total: 2 });
        await Promise.resolve();
      });
      return { calls, result: hook.result };
    }

    it('reads as many items as are shown, with no loading state', async () => {
      const { calls, result } = await shown();
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls[1]?.page).toEqual({ limit: 2 });
      expect(result.current).toMatchObject({ loading: false, loadingMore: false, items: [1, 2] });
      await act(async () => {
        calls[1]?.resolve({ items: [0, 1, 2], more: false, total: 3 });
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [0, 1, 2], total: 3, error: undefined });
    });

    it('keeps the rows a new one pushed out of the head, whole and in order', async () => {
      const { calls, fetch } = manual();
      const { result } = renderHook(() => usePagedList(QUERY, fetch));
      await act(async () => {
        calls[0]?.resolve({ items: [1, 2, 3], more: false, total: 3 });
        await Promise.resolve();
      });
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls[1]?.page).toEqual({ limit: 3 });
      // A server that keeps to the limit: the new row, and the listing goes on after 2.
      await act(async () => {
        calls[1]?.resolve({ items: [0, 1, 2], more: true, cursor: 'c', total: 4 });
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [0, 1, 2, 3], total: 4, more: false });
    });

    it('leaves no hole past the limit when a row joins the head', async () => {
      const { calls, fetch } = manual();
      const { result } = renderHook(() => usePagedList(QUERY, fetch, { maxLimit: 3 }));
      await act(async () => {
        calls[0]?.resolve({ items: range(1, 4), more: true, cursor: 'c1' });
        await Promise.resolve();
      });
      act(() => {
        result.current.loadMore();
      });
      await act(async () => {
        calls[1]?.resolve({ items: range(4, 7), more: true, cursor: 'c2' });
        await Promise.resolve();
      });
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls[2]?.page).toEqual({ limit: 3 });
      await act(async () => {
        calls[2]?.resolve({ items: [0, 1, 2], more: true, cursor: 'c' });
        await Promise.resolve();
      });
      // Row 3 fell out of the head and is past no limit: it stays.
      expect(result.current.items).toEqual([0, 1, 2, 3, 4, 5, 6]);
      act(() => {
        result.current.loadMore();
      });
      // More goes on after the rows that were shown.
      expect(calls[3]?.page).toEqual({ cursor: 'c2' });
    });

    it('takes a head that shares no row with the list as the listing', async () => {
      const { calls, result } = await shown();
      act(() => {
        result.current.refreshQuietly();
      });
      await act(async () => {
        calls[1]?.resolve({ items: [8, 9], more: true, cursor: 'c' });
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [8, 9], more: true });
    });

    it('keeps the notice that the listing started over', async () => {
      const { calls, fetch } = manual();
      const { result } = renderHook(() => usePagedList(QUERY, fetch));
      await act(async () => {
        calls[0]?.resolve({ items: [1, 2], more: true, cursor: 'c1' });
        await Promise.resolve();
      });
      act(() => {
        result.current.loadMore();
      });
      await act(async () => {
        calls[1]?.reject(new ApiError(400, 'cursor_expired', 'expired'));
        await Promise.resolve();
      });
      await waitFor(() => {
        expect(calls).toHaveLength(3);
      });
      await act(async () => {
        calls[2]?.resolve({ items: [1, 2], more: false });
        await Promise.resolve();
      });
      expect(result.current.restarted).toBe(true);
      act(() => {
        result.current.refreshQuietly();
      });
      await act(async () => {
        calls[3]?.resolve({ items: [0, 1, 2], more: false });
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [0, 1, 2], restarted: true });
    });

    it('shows no error when it fails, and asks again the next time', async () => {
      const { calls, result } = await shown();
      act(() => {
        result.current.refreshQuietly();
      });
      await act(async () => {
        calls[1]?.reject(new ApiError(503, 'internal', 'busy'));
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [1, 2], total: 2, error: undefined });
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls).toHaveLength(3);
      // The same failure of a refresh the page asked for is shown, as before.
      await act(async () => {
        calls[2]?.resolve({ items: [1, 2], more: false, total: 2 });
        await Promise.resolve();
      });
      act(() => {
        result.current.refresh();
      });
      const busy = new ApiError(503, 'internal', 'busy');
      await act(async () => {
        calls[3]?.reject(busy);
        await Promise.resolve();
      });
      expect(result.current).toMatchObject({ items: [1, 2], error: busy });
    });

    it('asks nothing before the first page, over More or another refresh, or while a failure is shown', async () => {
      const { calls, fetch } = manual();
      const { result } = renderHook(() => usePagedList(QUERY, fetch));
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls).toHaveLength(1);
      expect(calls[0]?.signal.aborted).toBe(false);
      await act(async () => {
        calls[0]?.resolve({ items: [1, 2], more: true, cursor: 'c1' });
        await Promise.resolve();
      });

      act(() => {
        result.current.loadMore();
      });
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls).toHaveLength(2);
      expect(calls[1]?.signal.aborted).toBe(false);
      await act(async () => {
        calls[1]?.resolve({ items: [3], more: false });
        await Promise.resolve();
      });

      act(() => {
        result.current.refreshQuietly();
      });
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls).toHaveLength(3);
      await act(async () => {
        calls[2]?.resolve({ items: [1, 2, 3], more: false });
        await Promise.resolve();
      });

      // A failure the page shows waits for Retry.
      act(() => {
        result.current.reload();
      });
      const later = new ApiError(429, 'refused', 'later', undefined, undefined, 30);
      await act(async () => {
        calls[3]?.reject(later);
        await Promise.resolve();
      });
      expect(result.current.error).toBe(later);
      act(() => {
        result.current.refreshQuietly();
      });
      expect(calls).toHaveLength(4);
    });
  });
});
