// What the viewer may still read, asked and answered in any order.

import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';

import type { ApiClient } from '../../api/client';
import type { Session } from '../../api/generated';
import { SESSION, fakeClient } from '../../test/fixtures';
import { publishMemoryChange } from '../../live/changes';
import { SyntheticServer } from '../history/synthetic';
import { HARBOR, HARBOR_VAULTS } from '../history/testing';
import type { Ask } from './range';
import { useHistory, type HistoryState } from './useHistory';

const SIGNED: Session = { ...SESSION, vaults: { read: [HARBOR], write: [] } };
const OPEN = SIGNED;
const SHUT: Session = { ...SESSION, vaults: { read: [], write: [] } };
const ask = (from: string): Ask => ({
  scope: { vaults: [HARBOR] },
  from,
  to: '2026-06-01',
  time: 'effective',
});

function setup() {
  const server = new SyntheticServer(HARBOR_VAULTS);
  const looks: Array<{ answer: (session: Session) => void; fail: () => void }> = [];
  const api = {
    ...fakeClient(),
    get: server.get,
    call: server.call,
    session: () =>
      new Promise<Session>((resolve, reject) => {
        looks.push({
          answer: resolve,
          fail: () => {
            reject(new Error('no answer'));
          },
        });
      }),
  } as unknown as ApiClient;
  const first = ask('2026-02-01');
  type Props = { of: Ask; session?: Session };
  const hook = renderHook<HistoryState, Props>(
    ({ of, session = SIGNED }: Props) => useHistory(api, session, of),
    {
      initialProps: { of: first },
    },
  );
  return { looks, first, ...hook };
}
type Setup = ReturnType<typeof setup>;

const settle = (looks: Setup['looks'], n: number, session: Session) =>
  act(async () => {
    looks[n]?.answer(session);
    await Promise.resolve();
  });

/** The first range is on screen. */
async function shown() {
  const all = setup();
  await settle(all.looks, 0, OPEN);
  await waitFor(() => {
    expect(all.result.current.history).toBeDefined();
  });
  return all;
}

it('drops the days when an answer to an earlier range tells of a closed vault', async () => {
  const { looks, result, rerender } = await shown();
  act(() => {
    result.current.recheck();
  });
  rerender({ of: ask('2026-03-01') });
  expect(looks).toHaveLength(3);
  // The later question is answered first, before the vault closes.
  await settle(looks, 2, OPEN);
  await waitFor(() => {
    expect(result.current.history?.frames[0]?.day).toBe('2026-03-01');
  });
  await settle(looks, 1, SHUT);
  // Which of the two is true is for the server to say.
  expect(looks).toHaveLength(4);
  expect(result.current.checking).toBe(true);
  await settle(looks, 3, SHUT);
  expect(result.current).toMatchObject({ history: undefined, closed: [HARBOR] });
  // They do not come back by themselves.
  act(() => {
    result.current.recheck();
  });
  await settle(looks, 4, OPEN);
  expect(result.current).toMatchObject({ history: undefined, closed: [HARBOR] });
});

const refuse = (looks: Setup['looks'], n: number) =>
  act(async () => {
    looks[n]?.fail();
    await Promise.resolve();
  });

it('shows no day when the session cannot be asked for, and says why', async () => {
  const { looks, result, rerender } = setup();
  await refuse(looks, 0);
  expect(result.current).toMatchObject({ history: undefined, loading: false });
  expect(result.current.error?.message).toBe('no answer');
  // Asking again is a new question.
  rerender({ of: ask('2026-02-01') });
  await settle(looks, 1, OPEN);
  await waitFor(() => {
    expect(result.current.history).toBeDefined();
  });
  expect(result.current.error).toBeUndefined();
});

it('does not wait for ever when an older answer comes after a failure', async () => {
  const { looks, result, rerender } = await shown();
  act(() => {
    result.current.recheck();
  });
  rerender({ of: ask('2026-03-01') });
  await refuse(looks, 2);
  await settle(looks, 1, OPEN);
  expect(result.current).toMatchObject({ history: undefined, loading: false });
  expect(result.current.error?.message).toBe('no answer');
});

it('takes the days away when a refusal cannot be explained, but not after a plain look', async () => {
  const { looks, result } = await shown();
  act(() => {
    publishMemoryChange('look');
  });
  await waitFor(
    () => {
      expect(looks).toHaveLength(2);
    },
    { timeout: 3_000 },
  );
  await refuse(looks, 1);
  expect(result.current.history).toBeDefined();
  act(() => {
    result.current.recheck();
  });
  await refuse(looks, 2);
  expect(result.current.history).toBeUndefined();
  expect(result.current.error?.message).toBe('no answer');
});

it('holds the days back from a refusal until the server has said what may be read', async () => {
  const { looks, result } = await shown();
  act(() => {
    result.current.recheck();
    result.current.recheck();
  });
  expect(result.current.checking).toBe(true);
  // The first answer may be older than the second refusal.
  await settle(looks, 1, OPEN);
  expect(result.current.checking).toBe(true);
  await settle(looks, 2, OPEN);
  expect(result.current.checking).toBe(false);
  expect(result.current.history).toBeDefined();
});

it('takes no answer to an earlier sign-in for a later one', async () => {
  const { looks, result, rerender, first } = await shown();
  rerender({ of: first, session: { ...SIGNED } });
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(looks).toHaveLength(2);
  expect(result.current).toMatchObject({ history: undefined, loading: true });
  await settle(looks, 1, SHUT);
  expect(result.current).toMatchObject({ history: undefined, closed: [HARBOR] });
});

it('leaves it to the newer of two checks when the older one fails', async () => {
  const { looks, result } = await shown();
  act(() => {
    result.current.recheck();
    result.current.recheck();
  });
  await refuse(looks, 1);
  // Held back, and not dropped: the days are still there for when the answer comes.
  expect(result.current).toMatchObject({ checking: true, error: undefined });
  expect(result.current.history).toBeDefined();
  await settle(looks, 2, OPEN);
  expect(result.current).toMatchObject({ checking: false, error: undefined });
});

/** What a reader can see. */
const visible = ({ history, checking }: HistoryState) => history !== undefined && !checking;
const loaded = () => act(() => new Promise((resolve) => setTimeout(resolve, 100)));

it.each([
  ['the closure first', [1, 2]],
  ['the older answer first', [2, 1]],
])('never opens a closed vault with an answer from before: %s', async (_, order) => {
  const { looks, result, rerender } = await shown();
  // Two ranges in a row. The server takes the second look first, then the vault closes, and
  // then it takes the first.
  const answers: Record<number, Session> = { 1: SHUT, 2: OPEN };
  rerender({ of: ask('2026-03-01') });
  rerender({ of: ask('2026-04-01') });
  await loaded();
  for (const n of order) {
    await settle(looks, n, answers[n] ?? SHUT);
    if (answers[n] === SHUT || n !== order[0]) expect(visible(result.current)).toBe(false);
  }
  // One look more, sent since the closure was told, and it decides.
  expect(looks).toHaveLength(4);
  await settle(looks, 3, SHUT);
  expect(result.current).toMatchObject({ history: undefined, closed: [HARBOR] });
  expect(looks).toHaveLength(4);
});

it('shows the days again when the vault was opened again since', async () => {
  const { looks, result, rerender } = await shown();
  rerender({ of: ask('2026-03-01') });
  rerender({ of: ask('2026-04-01') });
  await loaded();
  await settle(looks, 1, SHUT);
  await settle(looks, 2, OPEN);
  expect(visible(result.current)).toBe(false);
  await settle(looks, 3, OPEN);
  expect(visible(result.current)).toBe(true);
  expect(result.current.history?.frames[0]?.day).toBe('2026-04-01');
});

it('asks once more when the vault closed a second time while it was looked into', async () => {
  const { looks, result, rerender } = await shown();
  for (const day of ['2026-03-01', '2026-03-02', '2026-03-03']) rerender({ of: ask(day) });
  await loaded();
  await settle(looks, 1, SHUT);
  expect(looks).toHaveLength(5);
  // The server took the new look while the vault was open again, and look 2 after that, when
  // it was closed again. The news of the second time comes first.
  await settle(looks, 2, SHUT);
  await settle(looks, 4, OPEN);
  expect(visible(result.current)).toBe(false);
  expect(looks).toHaveLength(6);
  await settle(looks, 3, OPEN);
  expect(visible(result.current)).toBe(false);
  await settle(looks, 5, SHUT);
  expect(result.current).toMatchObject({ history: undefined, closed: [HARBOR] });
});

it('shows no day on the word of an answer older than a closure, in any order', async () => {
  let seed = 7;
  const pick = (below: number) => {
    seed = (seed * 48271) % 2147483647;
    return Math.floor((seed / 2147483647) * below);
  };
  let returns = 0;
  for (let round = 0; round < 400; round += 1) {
    const { looks, result, rerender, unmount } = await shown();
    /** Looks that the server has not taken yet, and its answers that are on their way. */
    const waiting: number[] = [];
    const answers: Array<{ look: number; at: number; open: boolean }> = [];
    let [seen, now, open] = [1, 0, true];
    /** When the server took the look of the latest answer of each kind that has arrived. */
    const told = { open: 0, shut: -1 };
    const take = () => {
      while (seen < looks.length) waiting.push(seen++);
      for (const look of waiting.splice(pick(waiting.length), 1)) {
        answers.push({ look, at: (now += 1), open });
      }
    };
    const give = async () => {
      for (const answer of answers.splice(pick(answers.length), 1)) {
        const kind = answer.open ? 'open' : 'shut';
        told[kind] = Math.max(told[kind], answer.at);
        await settle(looks, answer.look, answer.open ? OPEN : SHUT);
      }
    };
    const check = () => {
      if (!visible(result.current)) return;
      expect(told.open, `round ${String(round)}`).toBeGreaterThan(told.shut);
      if (told.shut > 0) returns += 1;
    };
    for (let move = 0; move < 24; move += 1) {
      const kind = pick(6);
      if (kind === 0) rerender({ of: ask(`2026-03-${String(10 + pick(9))}`) });
      else if (kind === 1) {
        act(() => {
          result.current.recheck();
        });
      } else if (kind === 2) open = !open;
      else if (kind === 3) await give();
      else take();
      check();
    }
    // All of them arrive in the end: the server is not asked for ever, and the last word holds.
    open = false;
    act(() => {
      result.current.recheck();
    });
    for (let move = 0; move < 60; move += 1) {
      take();
      await give();
      check();
    }
    expect(waiting.length + answers.length + looks.length - seen).toBe(0);
    expect(result.current).toMatchObject({ history: undefined, checking: false });
    unmount();
  }
  // Days did come back too, on the word of a later answer.
  expect(returns).toBeGreaterThan(20);
}, 30_000);
