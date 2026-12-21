import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it } from 'vitest';

import { SessionProvider } from '../app/session';
import type { ApiClient } from './client';
import { SESSION } from '../test/fixtures';
import { useToolQuery } from './hooks';

/** A client whose calls each wait until the test settles them. */
function deferredClient() {
  const pending: Array<{ args: unknown; resolve: (value: unknown) => void }> = [];
  const client: ApiClient = {
    session: () => Promise.resolve(SESSION),
    call: (_tool, args) =>
      new Promise((resolve) => {
        pending.push({ args, resolve: resolve as (value: unknown) => void });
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
});
