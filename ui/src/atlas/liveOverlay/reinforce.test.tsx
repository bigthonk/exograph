// Which live writes reinforce a claim, from a made-up memory: a separate source does, a
// copy, a replay, a hidden source and an answer cut short do not.

import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import type { LiveEvent } from '../../live/types';
import { forgetEvidence } from '../live/evidence';
import { burst, DISPUTED, type Observation } from '../resonance/testing';
import { trailPulse, trailStep } from '../trails/step';
import { MAX_CALLS, weigh } from './reinforce';
import {
  call,
  CLAIM,
  COPIED,
  memoryApi,
  OTHER,
  read,
  REINFORCED,
  VAULT,
  VISIT,
  write,
  WRITER,
} from './testing';
import { MAX_WRITES, useReinforcement } from './useReinforcement';

const VIEWER = ['person:kim'];

beforeEach(() => {
  forgetEvidence();
});

const isLate = vi.fn(() => false);

async function settle() {
  for (let i = 0; i < 12; i += 1) await act(() => new Promise((go) => setTimeout(go, 0)));
}

async function publish(...events: LiveEvent[]) {
  act(() => {
    for (const event of events) publishLiveEvent(event);
  });
  await settle();
}

function watching(memory: Parameters<typeof memoryApi>[0], hidden?: readonly string[]) {
  const made = memoryApi(memory, hidden);
  const hook = renderHook(
    ({ on, scope }) => useReinforcement(on, made.api, VIEWER, scope, isLate),
    {
      initialProps: { on: true, scope: 'a' },
    },
  );
  return { ...made, ...hook, claims: () => hook.result.current.claims };
}

const visit = () => write(OTHER, 'visit.md', VISIT.id);

describe('a claim is reinforced', () => {
  it('when a live write endorses it with a source of its own', async () => {
    const { claims, asked } = watching(REINFORCED);
    await publish(visit());
    expect(claims()).toHaveLength(1);
    const [claim] = claims();
    expect(claim?.resonance).toMatchObject({ claim: CLAIM, reinforced: true, loaded: true });
    expect(claim?.before).toMatchObject({ reinforced: false, loaded: true });
    // The line's evidence, what it points at, then the claim and what is behind it.
    expect(asked[0]?.args).toMatchObject({ line_id: VISIT.id, kind: ['evidence'] });
    expect(asked[1]?.args).toMatchObject({
      line_id: VISIT.id,
      kind: ['relation', 'anchor', 'evidence'],
    });
    expect(asked.length).toBeLessThanOrEqual(2 + MAX_CALLS);
    expect(asked.every(({ tool }) => tool === 'read' || tool === 'links')).toBe(true);
  });

  it('not by a line that repeats a source it has', async () => {
    const { claims } = watching(COPIED);
    await publish(write(WRITER, 'digest.md', 'd19e57000001'));
    expect(claims()).toEqual([]);
  });

  it('not by what this viewer may not read', async () => {
    const { claims } = watching(REINFORCED, ['sources/night-visit.md']);
    await publish(visit());
    expect(claims()).toEqual([]);
  });

  it('not by a read, a refused write, or a replayed one, which ask nothing', async () => {
    const { claims, asked } = watching(REINFORCED);
    await publish(read(OTHER, 'pump.md'), { ...visit(), ok: false });
    act(() => {
      publishLiveEvent(visit(), { replayed: true });
    });
    await settle();
    expect(claims()).toEqual([]);
    expect(asked).toEqual([]);
  });

  it('once by two writers at once, in the order they wrote', async () => {
    const { claims } = watching(DISPUTED);
    await publish(write(WRITER, 'review.md', 'a9ee00000001'), visit());
    expect(claims()).toHaveLength(1);
  });
});

it('reads a claim again when a later write disputes it, without calling that news', async () => {
  const { claims, state } = watching(REINFORCED);
  await publish(visit());
  const [first] = claims();
  state.memory = DISPUTED;
  await publish(write(WRITER, 'review.md', 'd15a00000001'));
  const [second] = claims();
  expect(second?.id).toBe(first?.id);
  expect(second?.resonance.reactions.some(({ state: of }) => of === 'contradiction')).toBe(true);
});

it('no longer lists a claim once what reinforced it was replaced', async () => {
  const { claims, state, result } = watching(REINFORCED);
  await publish(visit());
  expect(claims()).toHaveLength(1);
  const { newest } = result.current;
  expect(newest).toBe(claims()[0]?.id);
  const next = { id: '715170000002', says: 'It was the fuse.', by: 'person:priya' };
  state.memory = {
    ...REINFORCED,
    'visit.md': [{ ...VISIT, replaced: { by: next.id, on: '2026-11-06' } }, next],
  };
  await publish(write(OTHER, 'visit.md', next.id));
  expect(claims()).toEqual([]);
  // So that a claim listed before it does not become news again.
  expect(result.current.newest).toBe(newest);
});

it('looks at no more than so many writes of a burst', async () => {
  const { asked } = watching(burst(COPIED, 'sources/pump-log.md', 40));
  await publish(
    ...Array.from({ length: 40 }, (_, i) => {
      const n = String(i).padStart(4, '0');
      return write(WRITER, `copies/${n}.md`, `b0057000${n}`);
    }),
  );
  const looked = new Set(
    asked
      .filter(({ args }) => args.kind?.includes('evidence') && args.kind.length === 1)
      .map(({ args }) => args.line_id),
  );
  expect(looked.size).toBe(MAX_WRITES);
});

it('says nothing of a write that came late, and asks nothing', async () => {
  const { claims, asked } = watching(REINFORCED);
  isLate.mockReturnValueOnce(true);
  await publish(visit());
  expect(claims()).toEqual([]);
  expect(asked).toEqual([]);
});

it('reads a claim shown again even when the write endorses two others', async () => {
  const other = (n: number) => ({
    id: `e0000000000${n}`,
    says: `Claim ${n}`,
    src: ['sources/pump-log.md'],
  });
  const review = DISPUTED['review.md'];
  if (!Array.isArray(review)) throw new Error('no review');
  const { claims, state } = watching(REINFORCED);
  await publish(visit());
  state.memory = {
    ...DISPUTED,
    'others.md': [other(1), other(2)],
    'review.md': [
      ...(review as readonly Observation[]),
      { id: 'f00000000001', says: 'One', endorses: 'e00000000001' },
      { id: 'f00000000002', says: 'Two', endorses: 'e00000000002' },
    ],
  };
  const line_ids = ['f00000000001', 'f00000000002', 'd15a00000001'];
  const wrote = write(WRITER, 'review.md');
  await publish({ ...wrote, write: { vault: VAULT, note: 'review.md', line_ids } });
  const shown = claims().find(({ resonance }) => resonance.claim.line_id === CLAIM.line_id);
  expect(shown?.resonance.reactions.some(({ state: of }) => of === 'contradiction')).toBe(true);
});

it('does not judge by a part of what a new line points at', async () => {
  const { api } = memoryApi(REINFORCED);
  const calls: string[] = [];
  const short = {
    call: async (...args: Parameters<typeof api.call>) => {
      calls.push(args[0]);
      const answer = await api.call(...args);
      const { kind } = args[1] as { kind?: string[] };
      return kind?.join() === 'relation,anchor,evidence' ? { ...answer, more: true } : answer;
    },
  } as unknown as typeof api;
  const { result } = renderHook(() => useReinforcement(true, short, VIEWER, 'a', isLate));
  await publish(visit());
  expect(result.current.claims).toEqual([]);
  expect(calls).toHaveLength(2);
});

describe('stopping', () => {
  it('never numbers news as before: the map would take it for what has faded', async () => {
    const { claims, rerender } = watching(REINFORCED);
    await publish(visit());
    const [first] = claims();
    rerender({ on: true, scope: 'b' });
    await publish(visit());
    const [second] = claims();
    expect(second?.id).toBeGreaterThan(first?.id ?? Infinity);
  });

  it('asks nothing more when the lookup it waits for is aborted', async () => {
    const asked: string[] = [];
    const api = {
      call: (_tool: string, args: { kind: string[] }, { signal }: { signal: AbortSignal }) => {
        asked.push(args.kind.join());
        return new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => {
            reject(new DOMException('aborted', 'AbortError'));
          });
        });
      },
    } as unknown as Parameters<typeof useReinforcement>[1];
    const { rerender } = renderHook(({ on }) => useReinforcement(on, api, VIEWER, 'a', isLate), {
      initialProps: { on: true },
    });
    await publish(visit());
    expect(asked).toEqual(['evidence']);
    rerender({ on: false });
    await settle();
    expect(asked).toEqual(['evidence']);
  });

  it('ends the calls on their way and forgets the claims', async () => {
    const { claims, asked, rerender } = watching(REINFORCED);
    await publish(visit());
    expect(claims()).toHaveLength(1);
    rerender({ on: true, scope: 'b' });
    expect(claims()).toEqual([]);
    const before = asked.length;
    act(() => {
      publishLiveEvent(visit());
    });
    rerender({ on: false, scope: 'b' });
    await settle();
    expect(claims()).toEqual([]);
    expect(asked.length - before).toBeLessThanOrEqual(1);
    expect(asked.at(-1)?.signal?.aborted).toBe(true);
    await publish(visit());
    expect(asked.length - before).toBeLessThanOrEqual(1);
  });

  it('shows nothing for another viewer than the one who asked', async () => {
    const { claims } = watching(REINFORCED);
    act(() => {
      publishLiveEvent(visit());
    });
    const { storeToken } = await import('../../api/token');
    storeToken('another');
    await settle();
    expect(claims()).toEqual([]);
  });
});

describe('a claim that cannot be read whole', () => {
  const signal = new AbortController().signal;
  const fresh = { lines: [], links: [] };

  it('is not judged when an answer was cut, or more calls were needed', async () => {
    const { api } = memoryApi(REINFORCED);
    const cut = {
      call: vi.fn(async (...args: Parameters<typeof api.call>) => {
        const answer = await api.call(...args);
        return args[0] === 'links' ? { ...answer, cut: true } : answer;
      }),
    } as unknown as typeof api;
    expect(await weigh(cut, CLAIM, fresh, signal)).toBeNull();

    const { api: long, asked } = memoryApi(burst(COPIED, 'sources/pump-log.md', 60));
    expect(await weigh(long, CLAIM, fresh, signal)).toBeNull();
    expect(asked).toHaveLength(MAX_CALLS);
  });

  it('names every vault and note its answer came from', async () => {
    const { api } = memoryApi(REINFORCED);
    const found = await weigh(api, CLAIM, fresh, signal);
    expect(found?.vaults).toEqual(new Set([VAULT]));
    expect([...(found?.notes ?? [])].map((id) => id.split('\u0000')[1]).sort()).toEqual([
      'digest.md',
      'pump.md',
      'scout.md',
      'sources/night-visit.md',
      'sources/pump-log.md',
      'visit.md',
    ]);
  });
});

it('knows the reads it made itself from the viewer’s other calls', async () => {
  const { result } = watching(REINFORCED);
  // Both read the claim's note before the stream has told of either.
  await publish(visit(), visit());
  const own = { session: 'ui', chain: VIEWER };
  const step = (event: LiveEvent) => {
    const pulse = trailPulse(event);
    if (!pulse) throw new Error('no pulse');
    return trailStep('x', 'live', 0, event, pulse);
  };
  const mine = { ...read(own, 'pump.md'), via: 'ui' as const };
  const again = { ...read(own, 'pump.md'), via: 'ui' as const, t: '2026-12-25T00:00:00.500Z' };
  const later = { ...read(own, 'pump.md'), via: 'ui' as const, t: '2026-12-25T00:00:01.000Z' };
  await publish(mine, again, later);
  expect(result.current.isOwnRead(step(mine))).toBe(true);
  expect(result.current.isOwnRead(step(again))).toBe(true);
  // Nor is an assistant's, in the same millisecond.
  expect(result.current.isOwnRead(step({ ...mine, chain: OTHER.chain }))).toBe(false);
  // Two calls were made for the note: the next read of it is the viewer's.
  expect(result.current.isOwnRead(step(later))).toBe(false);
  expect(
    result.current.isOwnRead(
      step(
        call(OTHER, 'read', {
          touched: [{ kind: 'note', vault: VAULT, note: 'pump.md' }],
          subject: { kind: 'note', vault: VAULT, note: 'pump.md' },
        }),
      ),
    ),
  ).toBe(false);
});
