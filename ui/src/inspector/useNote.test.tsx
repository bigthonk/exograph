import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it } from 'vitest';

import type { ApiClient } from '../api/client';
import type { ReadResult } from '../api/generated';
import { SessionProvider } from '../app/session';
import { NOTE, NOTE_READ, VAULT } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { useNote } from './useNote';

/** A client whose reads each wait until the test answers them. */
function deferredClient() {
  const reads: Array<{ signal: AbortSignal | undefined; resolve: (read: ReadResult) => void }> = [];
  const client: ApiClient = {
    session: () => Promise.resolve(SESSION),
    call: (_tool, _args, options) =>
      new Promise((resolve) => {
        reads.push({ signal: options?.signal, resolve: resolve as (read: ReadResult) => void });
      }),
    get: () => Promise.reject(new Error('not used')),
    openSession: () => Promise.reject(new Error('not used')),
    closeSession: () => Promise.reject(new Error('not used')),
    post: () => Promise.reject(new Error('not used')),
  };
  return { client, reads };
}

/** The note as a later read has it: the same lines under another checksum. */
const LATER_READ: ReadResult = {
  ...NOTE_READ,
  loc: { ...NOTE_READ.loc, checksum: `sha256:${'e'.repeat(64)}` },
};

describe('a refresh of the open note that is called off', () => {
  async function refreshing() {
    const { client, reads } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useNote({ note: NOTE, vault: VAULT }), { wrapper });
    await waitFor(() => {
      expect(reads).toHaveLength(1);
    });
    await act(async () => {
      reads[0]?.resolve(NOTE_READ);
      await Promise.resolve();
    });
    expect(result.current.reads).toEqual([NOTE_READ]);
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(reads).toHaveLength(2);
    });
    expect(result.current.refreshing).toBe(true);
    return { result, reads };
  }

  it('ends its read at once, so an answer before the next render is not put in place', async () => {
    const { result, reads } = await refreshing();
    // The answer comes after the call-off and before React has rendered it.
    await act(async () => {
      result.current.cancelRefresh();
      reads[1]?.resolve(LATER_READ);
      await Promise.resolve();
    });
    expect(reads[1]?.signal?.aborted).toBe(true);
    expect(result.current.reads).toEqual([NOTE_READ]);
    expect(result.current.refreshing).toBe(false);
    expect(result.current.refreshes).toBe(0);
    // The next refresh starts afresh, and lands whole.
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => {
      expect(reads).toHaveLength(3);
    });
    await act(async () => {
      reads[2]?.resolve(LATER_READ);
      await Promise.resolve();
    });
    expect(result.current.reads).toEqual([LATER_READ]);
    expect(result.current.refreshes).toBe(1);
  });

  it('ends nothing when no refresh is on its way', async () => {
    const { client, reads } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const { result } = renderHook(() => useNote({ note: NOTE, vault: VAULT }), { wrapper });
    await waitFor(() => {
      expect(reads).toHaveLength(1);
    });
    // The first read is the person's: a call-off leaves it alone.
    act(() => {
      result.current.cancelRefresh();
    });
    expect(reads[0]?.signal?.aborted).toBe(false);
    await act(async () => {
      reads[0]?.resolve(NOTE_READ);
      await Promise.resolve();
    });
    expect(result.current.reads).toEqual([NOTE_READ]);
  });
});
