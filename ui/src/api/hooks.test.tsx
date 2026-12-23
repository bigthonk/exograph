import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SessionProvider } from '../app/session';
import { ApiError, type ApiClient } from './client';
import { SESSION } from '../test/fixtures';
import { publishMemoryChange, subscribeMemoryReadings } from '../live/changes';
import { useToolQuery } from './hooks';

/** A client whose calls each wait until the test settles them. */
function deferredClient() {
  const pending: Array<{
    args: unknown;
    signal: AbortSignal | undefined;
    resolve: (value: unknown) => void;
    reject: (error: unknown) => void;
  }> = [];
  const client: ApiClient = {
    session: () => Promise.resolve(SESSION),
    call: (_tool, args, options) =>
      new Promise((resolve, reject) => {
        pending.push({
          args,
          signal: options?.signal,
          resolve: resolve as (value: unknown) => void,
          reject,
        });
      }),
    get: () => Promise.reject(new Error('not used')),
    openSession: () => Promise.reject(new Error('not used')),
    closeSession: () => Promise.reject(new Error('not used')),
    post: () => Promise.reject(new Error('not used')),
  };
  return { client, pending };
}

describe('useToolQuery', () => {
  it('never lets an older answer replace a newer one', async () => {
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result, rerender } = renderHook(
      ({ query }: { query: string }) => useToolQuery('search', { query }),
      { wrapper, initialProps: { query: 'old' } },
    );
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });
    rerender({ query: 'new' });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    // The newer call answers first, then the older one.
    await act(async () => {
      pending[1]?.resolve({ results: ['new'] });
      await Promise.resolve();
    });
    await act(async () => {
      pending[0]?.resolve({ results: ['old'] });
      await Promise.resolve();
    });
    expect(result.current.loading).toBe(false);
    expect(result.current.data).toEqual({ results: ['new'] });
  });

  it('makes no call without arguments', () => {
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useToolQuery('search', null), { wrapper });
    expect(result.current).toMatchObject({ loading: false, data: undefined });
    expect(pending).toHaveLength(0);
  });

  /** A query with its first answer in place. */
  async function answered() {
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useToolQuery('search', { query: 'kestrel' }), { wrapper });
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });
    await act(async () => {
      pending[0]?.resolve({ hits: ['thursday'] });
      await Promise.resolve();
    });
    expect(result.current).toMatchObject({ loading: false, data: { hits: ['thursday'] } });
    return { result, pending };
  }

  it('refreshes without a loading state, and shows the old answer until the new one', async () => {
    const { result, pending } = await answered();
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    expect(pending[1]?.args).toEqual({ query: 'kestrel' });
    expect(result.current).toMatchObject({ loading: false, data: { hits: ['thursday'] } });
    await act(async () => {
      pending[1]?.resolve({ hits: ['thursday', 'friday'] });
      await Promise.resolve();
    });
    expect(result.current).toMatchObject({
      loading: false,
      error: undefined,
      data: { hits: ['thursday', 'friday'] },
    });
  });

  it('keeps the answer it has when a refresh fails', async () => {
    const { result, pending } = await answered();
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    await act(async () => {
      pending[1]?.reject(new ApiError(503, 'internal', 'busy'));
      await Promise.resolve();
    });
    expect(result.current).toMatchObject({
      loading: false,
      error: undefined,
      data: { hits: ['thursday'] },
    });
  });

  it('does not start a call over that is not answered yet, and shows its failure as before', async () => {
    const { result, pending } = await answered();
    act(() => {
      result.current.reload();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    expect(result.current.loading).toBe(true);
    // The reload is still on its way when the views are told to read again.
    act(() => {
      result.current.refresh();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(pending).toHaveLength(2);
    expect(pending[1]?.signal?.aborted).toBe(false);
    const busy = new ApiError(503, 'internal', 'busy');
    await act(async () => {
      pending[1]?.reject(busy);
      await Promise.resolve();
    });
    expect(result.current).toMatchObject({ loading: false, error: busy });

    // Nor is a failure that is shown asked about again: that is Retry's.
    act(() => {
      result.current.refresh();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(pending).toHaveLength(2);
    expect(result.current).toMatchObject({ loading: false, error: busy });
  });

  it('lets a refresh on its way finish instead of starting it over', async () => {
    const { result, pending } = await answered();
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    act(() => {
      result.current.refresh();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(pending).toHaveLength(2);
    expect(pending[1]?.signal?.aborted).toBe(false);
    await act(async () => {
      pending[1]?.resolve({ hits: ['thursday', 'friday'] });
      await Promise.resolve();
    });
    expect(result.current.data).toEqual({ hits: ['thursday', 'friday'] });
    // Once it is back, the next refresh asks; so does one after a refresh that failed.
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(3);
    });
    await act(async () => {
      pending[2]?.reject(new ApiError(503, 'internal', 'busy'));
      await Promise.resolve();
    });
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(4);
    });
  });

  it('shows the failure of a call it did not make quietly, though the request is the same', async () => {
    const first = deferredClient();
    const second = deferredClient();
    let client = first.client;
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result, rerender } = renderHook(() => useToolQuery('search', { query: 'kestrel' }), {
      wrapper,
    });
    await waitFor(() => {
      expect(first.pending).toHaveLength(1);
    });
    await act(async () => {
      first.pending[0]?.resolve({ hits: ['thursday'] });
      await Promise.resolve();
    });
    // Another client (a new session, say) makes the same request again.
    client = second.client;
    rerender();
    await waitFor(() => {
      expect(second.pending).toHaveLength(1);
    });
    const busy = new ApiError(503, 'internal', 'busy');
    await act(async () => {
      second.pending[0]?.reject(busy);
      await Promise.resolve();
    });
    expect(result.current.error).toBe(busy);
  });

  it('rests the readings for the time a refused refresh asks for, and for no other failure', async () => {
    const { result, pending } = await answered();
    const readings = vi.fn();
    const stop = subscribeMemoryReadings(readings);
    // A failure the page shows holds its own wait: it rests nothing.
    act(() => {
      result.current.reload();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    await act(async () => {
      pending[1]?.reject(new ApiError(429, 'refused', 'later', undefined, undefined, 30));
      await Promise.resolve();
    });
    publishMemoryChange('look');
    await waitFor(
      () => {
        expect(readings).toHaveBeenCalledTimes(1);
      },
      { timeout: 1000 },
    );
    act(() => {
      result.current.reload();
    });
    await act(async () => {
      pending[2]?.resolve({ hits: ['thursday'] });
      await Promise.resolve();
    });

    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(pending).toHaveLength(4);
    });
    await act(async () => {
      pending[3]?.reject(new ApiError(429, 'refused', 'later', undefined, undefined, 2));
      await Promise.resolve();
    });
    publishMemoryChange('look');
    await new Promise((resolve) => setTimeout(resolve, 1500));
    expect(readings).toHaveBeenCalledTimes(1);
    await waitFor(
      () => {
        expect(readings).toHaveBeenCalledTimes(2);
      },
      { timeout: 2000 },
    );
    stop();
  });

  it('does not start the first call over either', async () => {
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useToolQuery('search', { query: 'kestrel' }), { wrapper });
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });
    act(() => {
      result.current.refresh();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(pending).toHaveLength(1);
    expect(pending[0]?.signal?.aborted).toBe(false);
  });

  it('refreshes nothing without arguments', () => {
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useToolQuery('search', null), { wrapper });
    act(() => {
      result.current.refresh();
    });
    expect(pending).toHaveLength(0);
  });
});
