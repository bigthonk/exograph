// Live firing paints the frame's live calls only while it is on (design spec 8.6).

import { renderHook } from '@testing-library/react';
import { act, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ApiClient } from '../../api/client';
import type { LinksResult } from '../../api/generated';
import { forgetEvidence } from './evidence';

import { publishLiveEvent } from '../../live/bus';
import { finishedCall } from '../../live/fixture';
import { subscribeAtlas, type AtlasSignal } from '../firing';
import { useLiveFiring } from './useLiveFiring';

let unsubscribe: (() => void) | undefined;
afterEach(() => {
  unsubscribe?.();
  unsubscribe = undefined;
  forgetEvidence();
});

function listen(): AtlasSignal[] {
  const heard: AtlasSignal[] = [];
  unsubscribe = subscribeAtlas((signal) => {
    heard.push(signal);
  });
  return heard;
}

const SEARCH = finishedCall({
  seq: 1,
  tool: 'search',
  touched: [{ kind: 'note', vault: 'org', note: 'handbook.md' }],
});

describe('live firing', () => {
  it('paints nothing while off, the default', () => {
    const heard = listen();
    renderHook(() => useLiveFiring(false));
    publishLiveEvent(SEARCH);
    expect(heard).toEqual([]);
  });

  it('paints each live call while on, and stops when turned off', () => {
    const heard = listen();
    const { rerender, unmount } = renderHook(({ on }) => useLiveFiring(on), {
      initialProps: { on: true },
    });
    publishLiveEvent(SEARCH);
    // A call that names no place paints nothing.
    publishLiveEvent(finishedCall({ seq: 2, tool: 'status' }));
    expect(heard).toEqual([
      { type: 'pulse', pulse: { kind: 'hit', places: [{ vault: 'org', note: 'handbook.md' }] } },
    ]);
    rerender({ on: false });
    publishLiveEvent(SEARCH);
    expect(heard).toHaveLength(1);
    rerender({ on: true });
    unmount();
    publishLiveEvent(SEARCH);
    expect(heard).toHaveLength(1);
  });

  describe('a write', () => {
    const WRITE = finishedCall({
      seq: 5,
      tool: 'note_append',
      write: { vault: 'org', note: 'handbook.md', line_ids: ['l1'] },
    });
    const RUNBOOK = {
      vault: 'team/platform',
      note: 'runbook.md',
      checksum: `sha256:${'0'.repeat(64)}`,
    };

    /** An API whose `links` answers once `answer` is called. */
    function heldLinks() {
      let answer: () => void = () => undefined;
      const call = vi.fn(
        (_tool: string, _args: unknown, options?: { signal?: AbortSignal }) =>
          new Promise<LinksResult>((resolve, reject) => {
            options?.signal?.addEventListener('abort', () => {
              reject(new DOMException('aborted', 'AbortError'));
            });
            answer = () => {
              resolve({
                more: false,
                edges: [
                  {
                    kind: 'evidence',
                    from: {
                      ...RUNBOOK,
                      vault: 'org',
                      note: 'handbook.md',
                      line_id: 'l1',
                      lines: [3, 3],
                    },
                    to: RUNBOOK,
                    depth: 1,
                  },
                ],
              });
            };
          }),
      );
      const api = { call } as unknown as Pick<ApiClient, 'call'>;
      return { api, call, answer: () => answer() };
    }

    it('grows its line at once, then runs trails back to its evidence', async () => {
      const heard = listen();
      const { api, call, answer } = heldLinks();
      renderHook(() => useLiveFiring(true, api));
      publishLiveEvent(WRITE);
      expect(heard).toEqual([
        {
          type: 'pulse',
          pulse: { kind: 'write', places: [{ vault: 'org', note: 'handbook.md' }] },
        },
      ]);
      await waitFor(() => {
        expect(call).toHaveBeenCalledTimes(1);
      });
      await act(async () => {
        answer();
        await Promise.resolve();
      });
      await waitFor(() => {
        expect(heard).toHaveLength(2);
      });
      expect(heard[1]).toEqual({
        type: 'pulse',
        pulse: {
          kind: 'evidence',
          from: { vault: 'org', note: 'handbook.md' },
          places: [{ vault: 'team/platform', note: 'runbook.md' }],
        },
      });
    });

    it('drops trails still being asked for when Live is turned off', async () => {
      const heard = listen();
      const { api, call } = heldLinks();
      const { rerender } = renderHook(({ on }) => useLiveFiring(on, api), {
        initialProps: { on: true },
      });
      publishLiveEvent(WRITE);
      await waitFor(() => {
        expect(call).toHaveBeenCalledTimes(1);
      });
      const signal = (call.mock.calls[0]?.[2] as { signal?: AbortSignal } | undefined)?.signal;
      rerender({ on: false });
      expect(signal?.aborted).toBe(true);
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      expect(heard).toHaveLength(1);
    });

    it('calls no tool for a replayed step', async () => {
      listen();
      const { api, call } = heldLinks();
      renderHook(() => useLiveFiring(true, api));
      publishLiveEvent(WRITE, { replayed: true });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      expect(call).not.toHaveBeenCalled();
    });

    it('paints no trail that answers after Live was turned off', async () => {
      const heard = listen();
      // A client that does not stop on abort: the hook itself must drop the answer.
      let answer: () => void = () => undefined;
      const call = vi.fn(
        () =>
          new Promise<LinksResult>((resolve) => {
            answer = () => {
              resolve({
                more: false,
                edges: [
                  {
                    kind: 'evidence',
                    from: {
                      ...RUNBOOK,
                      vault: 'org',
                      note: 'handbook.md',
                      line_id: 'l1',
                      lines: [3, 3],
                    },
                    to: RUNBOOK,
                    depth: 1,
                  },
                ],
              });
            };
          }),
      );
      const api = { call } as unknown as Pick<ApiClient, 'call'>;
      const { rerender } = renderHook(({ on }) => useLiveFiring(on, api), {
        initialProps: { on: true },
      });
      publishLiveEvent(WRITE);
      await waitFor(() => {
        expect(call).toHaveBeenCalledTimes(1);
      });
      rerender({ on: false });
      await act(async () => {
        answer();
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      expect(heard).toHaveLength(1);
    });
  });
});
