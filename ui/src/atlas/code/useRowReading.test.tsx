// The reading of one row (issue 1374): a later reading takes the place of an earlier one,
// a failed one too, so nothing stays on the page from a time it could still be read.

import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ReadArgs, ReadResult } from '../../api/generated';
import { SessionProvider } from '../../app/session';
import { publishMemoryChange, quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { SESSION } from '../../test/fixtures';
import { lineLoc, noteLine } from './test-server';
import { useRowReading } from './useRowReading';

// The real one, watched: what is handed to the rest all views keep, and what is asked of
// their schedule.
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
/** Refused for now: `Retry-After: 60`. */
const later = new ApiError(429, 'refused', 'Later.', undefined, undefined, 60);
const C = lineLoc('latest.md', 2);

beforeEach(() => {
  vi.mocked(quietFailure).mockClear();
  vi.mocked(publishMemoryChange).mockClear();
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
    // On its way: the last answer stays.
    expect(result.current.reading).toBe(first);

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
    // Nothing changed meanwhile: no further reading follows by itself.
    await Promise.resolve();
    expect(pending).toHaveLength(4);
  });

  it('reads once more when the memory changed while a reading was on its way', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY, C]));
    await calls(3);
    await settle(1, answer(BY));
    // B was read and C is not yet. B goes away now, and the views are told to read again:
    // twice, while this reading is still on its way.
    act(() => {
      result.current.refresh();
      result.current.refresh();
    });
    await Promise.resolve();
    expect(pending).toHaveLength(3);
    expect(pending[0]?.signal?.aborted).toBe(false);
    await settle(2, answer(C));
    // What was read is shown, and one more reading of the whole row follows at once.
    await calls(4);
    expect(result.current.reading?.by.map((b) => b.answer?.data !== undefined)).toEqual([
      true,
      true,
    ]);
    expect(pending[3]?.args).toMatchObject({ note: 'pricing.md' });
    await settle(3, answer(LOC, [BY, C]));
    await calls(6);
    await settle(4, gone);
    await settle(5, answer(C));
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(gone);
    });
    expect(result.current.reading?.by[0]?.answer?.data).toBeUndefined();
    // One reading for the two changes, and none after it.
    await Promise.resolve();
    expect(pending).toHaveLength(6);
    expect(publishMemoryChange).not.toHaveBeenCalled();
  });

  it('reads once more after a quiet reading that a change came under', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading).toBeDefined();
    });
    act(() => {
      result.current.refresh();
    });
    await calls(2);
    act(() => {
      result.current.refresh();
    });
    await Promise.resolve();
    // Not started over the one on its way, which is left to finish.
    expect(pending).toHaveLength(2);
    expect(pending[1]?.signal?.aborted).toBe(false);
    await settle(1, answer(LOC));
    await calls(3);
    await settle(2, answer(LOC));
    await Promise.resolve();
    expect(pending).toHaveLength(3);
  });

  it('leaves the reading it missed to the schedule when the server asked for time', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY]));
    await calls(2);
    act(() => {
      result.current.refresh();
    });
    await settle(1, later);
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);
    });
    // Not at once: the rest the failure asked for comes first, and the schedule keeps it.
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([later]);
    expect(vi.mocked(publishMemoryChange).mock.calls).toEqual([['look']]);
    await Promise.resolve();
    expect(pending).toHaveLength(2);
  });

  it('does not read on after a failure of the line itself, whatever came meanwhile', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    act(() => {
      result.current.refresh();
    });
    await settle(0, later);
    await waitFor(() => {
      expect(result.current.reading?.line.error).toBe(later);
    });
    await Promise.resolve();
    expect(pending).toHaveLength(1);
    // The failure is shown, and its button keeps the wait: nothing else is told of it.
    expect(quietFailure).not.toHaveBeenCalled();
    expect(publishMemoryChange).not.toHaveBeenCalled();
  });

  it('hands the wait of a replacement that failed to the rest all views keep, asked for or not', async () => {
    const { result, settle, calls } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY]));
    await calls(2);
    await settle(1, later);
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);
    });
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([later]);
    // The person asks again, and it is refused again.
    const again = new ApiError(429, 'refused', 'Later still.', undefined, undefined, 30);
    act(() => {
      result.current.reload();
    });
    await calls(3);
    await settle(2, answer(LOC, [BY]));
    await calls(4);
    await settle(3, again);
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(again);
    });
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([later, again]);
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
    // The change came before the reading that was asked for began: that one covers it.
    await Promise.resolve();
    expect(pending).toHaveLength(2);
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

  it('reads a replacement the server refused again only when the wait it asked for is over', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    try {
      const { client, pending } = deferredClient();
      const wrapper = ({ children }: { children: ReactNode }) => (
        <SessionProvider client={client}>{children}</SessionProvider>
      );
      const { result, unmount } = renderHook(
        () => {
          const row = useRowReading(LOC, true);
          useMemoryRefresh(row.refresh);
          return row;
        },
        { wrapper },
      );
      const step = (ms = 0) =>
        act(async () => {
          await vi.advanceTimersByTimeAsync(ms);
        });
      await step();
      expect(pending).toHaveLength(1);
      pending[0]?.resolve(answer(LOC, [BY]));
      await step();
      expect(pending).toHaveLength(2);
      pending[1]?.reject(later);
      await step();
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);

      // The memory changes two seconds on: every reading a write asks for falls in the wait.
      await step(2_000);
      act(() => {
        publishMemoryChange('write');
      });
      await step(57_000);
      expect(pending).toHaveLength(2);
      // The minute is over: one reading, of the whole row.
      await step(1_500);
      expect(pending).toHaveLength(3);
      expect(pending[2]?.args).toMatchObject({ note: 'pricing.md' });
      // Still shown meanwhile: the failure, and nothing of an earlier answer.
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);
      unmount();
    } finally {
      vi.useRealTimers();
    }
  });
});
