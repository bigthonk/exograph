// The reading of one row (issue 1374): a later reading takes the place of an earlier one,
// a failed one too, so nothing stays on the page from a time it could still be read.

import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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

  it('asks the schedule for one more reading when the memory changed under one on its way', async () => {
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
    // Left to finish, and nothing started over it.
    expect(pending).toHaveLength(3);
    expect(pending[0]?.signal?.aborted).toBe(false);
    expect(publishMemoryChange).not.toHaveBeenCalled();
    await settle(2, answer(C));
    await waitFor(() => {
      expect(result.current.reading?.by).toHaveLength(2);
    });
    // What was read is shown. The reading the changes asked for is not made here, where
    // nothing knows of a rest or a hidden page: the schedule is asked for it, once.
    expect(vi.mocked(publishMemoryChange).mock.calls).toEqual([['look']]);
    await Promise.resolve();
    expect(pending).toHaveLength(3);

    // The schedule calls: B is gone by now, and nothing of it stays.
    act(() => {
      result.current.refresh();
    });
    await calls(4);
    await settle(3, answer(LOC, [BY, C]));
    await calls(6);
    await settle(4, gone);
    await settle(5, answer(C));
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(gone);
    });
    expect(result.current.reading?.by[0]?.answer?.data).toBeUndefined();
    // Nothing changed under that one: no more is asked.
    expect(publishMemoryChange).toHaveBeenCalledTimes(1);
  });

  it('asks the schedule too after a quiet reading that a change came under', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading).toBeDefined();
    });
    expect(publishMemoryChange).not.toHaveBeenCalled();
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
    const before = result.current.reading;
    await settle(1, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading).not.toBe(before);
    });
    expect(vi.mocked(publishMemoryChange).mock.calls).toEqual([['look']]);
    expect(pending).toHaveLength(2);
  });

  it('tells of a refused replacement at once, though another read of the row is on its way', async () => {
    const { result, settle, calls } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY, C]));
    await calls(3);
    // B is refused. C takes its time.
    await settle(1, later);
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([later]);
    expect(result.current.reading).toBeUndefined();
    await settle(2, answer(C));
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);
    });
    // Told once.
    expect(quietFailure).toHaveBeenCalledTimes(1);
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
    // The failure is shown, and its button keeps the wait: the rest is not told of it.
    expect(quietFailure).not.toHaveBeenCalled();
    // The schedule calls, as it was asked to for the rows that can read: this one does not.
    act(() => {
      result.current.refresh();
    });
    await Promise.resolve();
    expect(pending).toHaveLength(1);
  });

  it('hands the wait of a replacement that failed to the rest all views keep, asked for or not', async () => {
    const { result, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC, [BY]));
    await calls(2);
    // Refused in a reading that was asked for: the first of a row is.
    await settle(1, later);
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer?.error).toBe(later);
    });
    expect(vi.mocked(quietFailure).mock.calls.map(([error]) => error)).toEqual([later]);

    // The row is asked for again within the minute, by a button of another part of it.
    act(() => {
      result.current.reload();
    });
    await calls(3);
    await settle(2, answer(LOC, [BY]));
    // The line is read. The line that replaces it is not asked for again in the wait: the
    // answer is when that wait is over, and nothing of the refusal.
    await waitFor(() => {
      expect(result.current.reading?.by[0]?.answer).toHaveProperty('until');
    });
    const held = result.current.reading?.by[0]?.answer;
    expect(held).toStrictEqual({ until: expect.any(Number) as number });
    const left = (held && 'until' in held ? held.until : 0) - Date.now();
    expect(left).toBeGreaterThan(55_000);
    expect(left).toBeLessThanOrEqual(60_000);
    expect(pending).toHaveLength(3);
    // The schedule was told once, of the refusal the server gave.
    expect(quietFailure).toHaveBeenCalledTimes(1);
  });

  it('reads again when the schedule calls between an answer and the render that shows it', async () => {
    const { result, calls, pending } = mount();
    await calls(1);
    // The callback the schedule holds until the next render is committed.
    const before = result.current.refresh;
    act(() => {
      before();
    });
    // The first answer comes, and the reading that was owed is asked of the schedule. It
    // calls at once, before anything was rendered again.
    await act(async () => {
      pending[0]?.resolve(answer(LOC));
      for (let i = 0; i < 20 && vi.mocked(publishMemoryChange).mock.calls.length === 0; i += 1) {
        await Promise.resolve();
      }
      expect(vi.mocked(publishMemoryChange).mock.calls).toEqual([['look']]);
      // Nothing was rendered since: the row still gives no reading.
      expect(result.current.reading).toBeUndefined();
      before();
    });
    await calls(2);
    expect(pending[1]?.args).toMatchObject({ note: 'pricing.md' });
    expect(result.current.reading?.line.data).toBeDefined();
    // The same callback from first to last: it goes by nothing a render holds.
    expect(result.current.refresh).toBe(before);
  });

  it('reads nothing, and owes nothing, for a row that went out of use as the schedule called', async () => {
    const { result, rerender, settle, calls, pending } = mount();
    await calls(1);
    await settle(0, answer(LOC));
    await waitFor(() => {
      expect(result.current.reading).toBeDefined();
    });
    // The schedule calls, and in the same render the row is no longer among those read.
    act(() => {
      result.current.refresh();
      rerender({ loc: LOC, wanted: false });
    });
    await Promise.resolve();
    expect(pending).toHaveLength(1);
    expect(result.current.reading).toBeUndefined();
    // Later calls find no reading on its way: nothing is owed for this row, ever.
    for (let i = 0; i < 3; i += 1) {
      act(() => {
        result.current.refresh();
      });
    }
    await Promise.resolve();
    expect(pending).toHaveLength(1);
    expect(publishMemoryChange).not.toHaveBeenCalled();
    // Wanted again: read as a row that is new.
    rerender({ loc: LOC, wanted: true });
    await calls(2);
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
});

describe('rows on the schedule all views share', () => {
  const OTHER = lineLoc('limits.md', 4);

  // The schedule remembers when it last read: each test starts a day after the one before.
  let clock = Date.now();

  /** Rows that read again when the schedule says so, under a clock the test moves. */
  function live(rows: NoteLoc[]) {
    clock += 86_400_000;
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], now: clock });
    const { client, pending } = deferredClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <SessionProvider client={client}>{children}</SessionProvider>
    );
    const hook = renderHook(
      ({ wanted }: { wanted: boolean[] }) =>
        rows.map((loc, i) => {
          // The rows of a test are the same from start to end.
          const row = useRowReading(loc, wanted[i] ?? true);
          useMemoryRefresh(row.refresh);
          return row;
        }),
      { wrapper, initialProps: { wanted: rows.map(() => true) } },
    );
    const step = (ms = 0) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });
    const answered = new Set<Pending>();
    /** Settles the oldest read of `note` that is still open. */
    const give = async (note: string, result: ReadResult | ApiError) => {
      const call = pending.find((c) => c.args.note === note && !answered.has(c));
      if (!call) throw new Error(`no open read of ${note}`);
      answered.add(call);
      if (result instanceof ApiError) call.reject(result);
      else call.resolve(result);
      await step();
    };
    const open = () => pending.filter((c) => !answered.has(c)).map((c) => c.args.note);
    return { ...hook, pending, step, give, open };
  }

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('reads a replacement the server refused again only when the wait it asked for is over', async () => {
    const { result, pending, step, give } = live([LOC]);
    await step();
    await give('pricing.md', answer(LOC, [BY]));
    await give('later.md', later);
    expect(result.current[0]?.reading?.by[0]?.answer?.error).toBe(later);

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
    expect(result.current[0]?.reading?.by[0]?.answer?.error).toBe(later);
  });

  it('makes the reading a change asked for when no row is reading, and not in a wait another row was given', async () => {
    // Two rows whose lines the same line replaces.
    const { result, pending, step, give, open } = live([LOC, OTHER]);
    await step();
    await give('pricing.md', answer(LOC, [C]));
    await give('limits.md', answer(OTHER, [C]));
    await give('latest.md', answer(C));
    await give('latest.md', answer(C));
    expect(open()).toEqual([]);
    expect(pending).toHaveLength(4);

    // The memory changes, and both rows read again.
    act(() => {
      publishMemoryChange('look');
    });
    await step(300);
    expect(open()).toEqual(['pricing.md', 'limits.md']);
    // It changes once more while both are reading.
    await step(1_000);
    act(() => {
      publishMemoryChange('look');
    });
    await step(300);
    expect(open()).toEqual(['pricing.md', 'limits.md']);

    // The first row is refused the replacement, for a minute. Only then does the second
    // row's line come back: the line that replaces it is not asked for in that minute.
    await give('pricing.md', answer(LOC, [C]));
    const refusedAt = Date.now();
    await give('latest.md', later);
    await give('limits.md', answer(OTHER, [C]));
    expect(open()).toEqual([]);
    expect(pending).toHaveLength(7);
    // The first row shows the refusal it was given. The second shows only when the wait
    // is over: the refusal was not an answer to it.
    expect(result.current[0]?.reading?.by[0]?.answer?.error).toBe(later);
    expect(result.current[1]?.reading?.by[0]?.answer).toStrictEqual({
      until: refusedAt + 60_000,
    });
    // The reading the second change asked for is owed. No row makes it in the wait.
    await step(58_000);
    expect(pending).toHaveLength(7);
    // Then one reading of each row follows, the line that replaces them with it, and none
    // after that.
    await step(2_500);
    expect(open()).toEqual(['pricing.md', 'limits.md']);
    await give('pricing.md', answer(LOC, [C]));
    await give('limits.md', answer(OTHER, [C]));
    expect(open()).toEqual(['latest.md', 'latest.md']);
    await give('latest.md', answer(C));
    await give('latest.md', answer(C));
    expect(result.current[1]?.reading?.by[0]?.answer?.data).toBeDefined();
    await step(30_000);
    expect(pending).toHaveLength(11);
  });

  it('asks for no more readings when a row went out of use as the schedule called', async () => {
    const { rerender, pending, step, give, open } = live([LOC, OTHER]);
    await step();
    await give('pricing.md', answer(LOC));
    await give('limits.md', answer(OTHER));
    // The memory changes. As the schedule calls, the second row stops being read.
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_300);
      rerender({ wanted: [true, false] });
    });
    await step();
    await give('pricing.md', answer(LOC));
    expect(open()).toEqual([]);
    const read = pending.length;
    // One more change: one reading of the row still in use, and then nothing by itself.
    act(() => {
      publishMemoryChange('look');
    });
    await step(1_300);
    expect(open()).toEqual(['pricing.md']);
    await give('pricing.md', answer(LOC));
    await step(120_000);
    expect(open()).toEqual([]);
    expect(pending).toHaveLength(read + 1);
  });

  it('waits for the last row to land before it asks, so that none is left out again', async () => {
    const { pending, step, give, open } = live([LOC, OTHER]);
    await step();
    // The memory changes while both rows are on their first reading.
    act(() => {
      publishMemoryChange('look');
    });
    await step(1_300);
    expect(open()).toEqual(['pricing.md', 'limits.md']);
    // One lands. The other takes five seconds more, and nothing is read meanwhile.
    await give('pricing.md', answer(LOC));
    await step(5_000);
    expect(open()).toEqual(['limits.md']);
    expect(pending).toHaveLength(2);
    // It lands: one reading of both, and no more.
    await give('limits.md', answer(OTHER));
    await step(1_300);
    expect(open()).toEqual(['pricing.md', 'limits.md']);
    await give('pricing.md', answer(LOC));
    await give('limits.md', answer(OTHER));
    await step(30_000);
    expect(pending).toHaveLength(4);
  });

  it('keeps a settled row from a line the server refused while the row that asked is still reading', async () => {
    // The first row's line has two replacements. The second row is replaced by one of them.
    const { result, pending, step, give, open } = live([LOC, OTHER]);
    await step();
    await give('limits.md', answer(OTHER, [BY]));
    await give('later.md', answer(BY));
    expect(result.current[1]?.reading?.by[0]?.answer?.data).toBeDefined();
    await give('pricing.md', answer(LOC, [BY, C]));
    // One is refused for a minute at once. The other takes its time.
    await give('later.md', later);
    expect(open()).toEqual(['latest.md']);
    expect(result.current[0]?.reading).toBeUndefined();

    // A write two seconds on: the settled row would read the refused line again.
    await step(2_000);
    act(() => {
      publishMemoryChange('write');
    });
    await step(56_000);
    expect(open()).toEqual(['latest.md']);
    expect(pending).toHaveLength(5);
    // When the minute is over it does.
    await step(2_500);
    expect(open()).toEqual(['latest.md', 'limits.md']);
  });

  it('goes on reading at every change when nothing came under a reading', async () => {
    const { pending, step, give, open } = live([LOC]);
    await step();
    await give('pricing.md', answer(LOC));
    for (const n of [2, 3]) {
      act(() => {
        publishMemoryChange('look');
      });
      await step(1_300);
      expect(open()).toEqual(['pricing.md']);
      await give('pricing.md', answer(LOC));
      expect(pending).toHaveLength(n);
    }
    // No reading is asked of the schedule by a row that missed none.
    await step(30_000);
    expect(pending).toHaveLength(3);
  });
});
