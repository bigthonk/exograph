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
