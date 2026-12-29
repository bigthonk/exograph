// The reading of one row (issue 1374): a later reading takes the place of an earlier one,
// a failed one too, so nothing stays on the page from a time it could still be read.

import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ReadArgs, ReadResult } from '../../api/generated';
import { SessionProvider } from '../../app/session';
import { quietFailure } from '../../live/changes';
import { SESSION } from '../../test/fixtures';
import { lineLoc, noteLine } from './test-server';
import { useRowReading } from './useRowReading';

// The real one, watched: what a quiet failure hands to the shared rest.
vi.mock('../../live/changes', { spy: true });

interface Pending {
  args: ReadArgs;
  signal: AbortSignal | undefined;
  resolve: (value: ReadResult) => void;
  reject: (error: unknown) => void;
}

/** A client whose reads each wait until the test settles them. */
function deferredClient() {
  const pending: Pending[] = [];
  const none = () => Promise.reject(new Error('not used'));
  const client: ApiClient = {
    session: () => Promise.resolve(SESSION),
    call: (_tool, args, options) =>
      new Promise((resolve, reject) => {
        pending.push({
          args: args as ReadArgs,
          signal: options?.signal,
          resolve: resolve as (value: ReadResult) => void,
          reject,
        });
      }),
    get: none,
    openSession: none,
    closeSession: none,
    post: none,
  };
  return { client, pending };
}

const LOC = lineLoc('pricing.md', 3);
const BY = lineLoc('later.md', 5);

function answer(loc: NoteLoc, by: NoteLoc[] = []): ReadResult {
  const line = noteLine(loc, 'Words', by.length > 0 ? { superseded_by: by } : {});
  return {
    loc: { vault: loc.vault, note: loc.note, checksum: 'sha256:0', lines: loc.lines ?? [1, 1] },
    text: `${line.raw}\n`,
    truncated: false,
    lines: [line.line],
  };
}

function mount(loc = LOC, wanted = true) {
  const { client, pending } = deferredClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <SessionProvider client={client}>{children}</SessionProvider>
  );
  const hook = renderHook(
    (props: { loc: NoteLoc; wanted: boolean }) => useRowReading(props.loc, props.wanted),
    { wrapper, initialProps: { loc, wanted } },
  );
  /** Settles the call at `index`, and lets what follows from it run. */
  const settle = async (index: number, result: ReadResult | ApiError) => {
    await act(async () => {
      const call = pending[index];
      if (!call) throw new Error(`no call ${String(index)}`);
      if (result instanceof ApiError) call.reject(result);
      else call.resolve(result);
      await Promise.resolve();
    });
  };
  const calls = (n: number) =>
    waitFor(() => {
      expect(pending).toHaveLength(n);
    });
  return { ...hook, pending, settle, calls };
}

const away = new ApiError(500, 'internal', 'Away');
const gone = new ApiError(404, 'not_found', 'no note');

beforeEach(() => {
  vi.mocked(quietFailure).mockClear();
});

describe('the reading of a row', () => {
  it('asks nothing until it is wanted, and nothing for a place it cannot name', async () => {
    const { result, rerender, pending, calls } = mount(LOC, false);
    await Promise.resolve();
    expect(pending).toHaveLength(0);
    expect(result.current.reading).toBeUndefined();
    act(() => {
      result.current.refresh();
      result.current.reload();
    });
    expect(pending).toHaveLength(0);
    rerender({ loc: { ...LOC, cut: true }, wanted: true });
    await Promise.resolve();
    expect(pending).toHaveLength(0);
    rerender({ loc: LOC, wanted: true });
    await calls(1);
    expect(pending[0]?.args).toEqual({
      note: 'pricing.md',
      vault: 'eng',
      lines: [3, 3],
      verbosity: 'detailed',
    });
  });

  it('reads the line, then what replaces it, and gives both as one answer', async () => {
    const { result, settle, calls } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY]));
    // The line is read, its replacement is not yet: nothing is shown of a half.
    await calls(2);
    expect(result.current.reading).toBeUndefined();
    await settle(1, answer(BY));
    await waitFor(() => {
      expect(result.current.reading?.by).toHaveLength(1);
    });
    expect(result.current.reading?.line.data?.lines).toHaveLength(1);
    expect(result.current.reading?.by[0]?.answer?.data).toBeDefined();
    expect(quietFailure).not.toHaveBeenCalled();
  });

  it('keeps the last answer while it reads again quietly, then replaces it whole', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY]));
    await calls(2);
    await settle(1, answer(BY));
    await waitFor(() => {
      expect(result.current.reading).toBeDefined();
    });
    const first = result.current.reading;

    act(() => {
      result.current.refresh();
    });
    await calls(3);
    // On its way: the last answer stays, and a second refresh starts nothing over it.
    expect(result.current.reading).toBe(first);
    act(() => {
      result.current.refresh();
    });
    await Promise.resolve();
    expect(pending).toHaveLength(3);

    // The line still names its replacement, which can no longer be read.
    await settle(2, answer(LOC, [BY]));
    await calls(4);
    expect(result.current.reading).toBe(first);
    await settle(3, gone);
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(gone);
    });
    expect(result.current.reading?.by[0]?.answer?.data).toBeUndefined();
    // Nothing on the page held that failure's wait: the shared rest is told of it.
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([gone]);
  });

  it('replaces a good answer by the failure of a quiet reading, and then waits to be asked', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading?.line.data).toBeDefined();
    });
    act(() => {
      result.current.refresh();
    });
    await calls(2);
    await settle(1, away);
    await waitFor(() => {
      expect(result.current.reading?.line.error).toBe(away);
    });
    expect(result.current.reading?.line.data).toBeUndefined();
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([away]);

    // A failure that is shown is not asked about again behind the person's back.
    act(() => {
      result.current.refresh();
    });
    await Promise.resolve();
    expect(pending).toHaveLength(2);

    // Asked for: nothing of the last reading shows meanwhile, and its failure is shown, not rested on.
    act(() => {
      result.current.reload();
    });
    await calls(3);
    expect(result.current.reading).toBeUndefined();
    await settle(2, away);
    await waitFor(() => {
      expect(result.current.reading?.line.error).toBe(away);
    });
    expect(quietFailure).toHaveBeenCalledTimes(1);
  });

  it('asks nothing quietly before the first answer, and lets no earlier answer replace a later one', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    act(() => {
      result.current.refresh();
    });
    await Promise.resolve();
    expect(pending).toHaveLength(1);

    act(() => {
      result.current.reload();
    });
    await calls(2);
    expect(pending[0]?.signal?.aborted).toBe(true);
    // The later call answers first, then the one it took the place of.
    await settle(1, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading?.line.data).toBeDefined();
    });
    await settle(0, away);
    expect(result.current.reading?.line.data).toBeDefined();
    expect(result.current.reading?.line.error).toBeUndefined();
  });

  it('starts over when the line is elsewhere, and not for a new checksum of its note', async () => {
    const { result, rerender, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading).toBeDefined();
    });
    rerender({ loc: { ...LOC, checksum: 'sha256:1' }, wanted: true });
    await Promise.resolve();
    expect(pending).toHaveLength(1);
    expect(result.current.reading).toBeDefined();

    const moved: NoteLoc = { ...LOC, lines: [4, 4] };
    rerender({ loc: moved, wanted: true });
    await calls(2);
    expect(pending[1]?.args).toMatchObject({ lines: [4, 4] });
    // The answer for the old place is not that of the new one.
    expect(result.current.reading).toBeUndefined();
    await settle(1, away);
    await waitFor(() => {
      expect(result.current.reading?.line.error).toBe(away);
    });
    // The first reading of a place is shown, so its failure is not a quiet one.
    expect(quietFailure).not.toHaveBeenCalled();
  });

  it('calls off the reading on its way when the row goes', async () => {
    const { unmount, calls, pending } = mount();
    await calls(1);
    unmount();
    expect(pending[0]?.signal?.aborted).toBe(true);
  });
});
