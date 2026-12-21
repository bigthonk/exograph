// Live firing reads events only while it is on, and paints each through the atlas door
// (design spec 8.6).

import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { finishedCall } from '../../live/fixture';
import type { LiveSource, StreamHandlers } from '../../live/types';
import { subscribeAtlas, type AtlasSignal } from '../firing';
import { useLiveFiring } from './useLiveFiring';

/** A source the test drives, recording each start and whether it was stopped. */
function drivenSource() {
  const runs: Array<{ handlers: StreamHandlers; signal: AbortSignal }> = [];
  const source: LiveSource = {
    start: (handlers, signal) => {
      runs.push({ handlers, signal });
    },
  };
  return { source, runs };
}

let unsubscribe: (() => void) | undefined;
afterEach(() => {
  unsubscribe?.();
  unsubscribe = undefined;
  vi.unstubAllGlobals();
});

function listen(): AtlasSignal[] {
  const heard: AtlasSignal[] = [];
  unsubscribe = subscribeAtlas((signal) => {
    heard.push(signal);
  });
  return heard;
}

describe('live firing', () => {
  it('reads nothing while off, the default', () => {
    const { source, runs } = drivenSource();
    const { result } = renderHook(() => useLiveFiring(false, source));
    expect(result.current).toBe('off');
    expect(runs).toEqual([]);
  });

  it('paints each event while on, and stops reading when turned off', () => {
    const heard = listen();
    const { source, runs } = drivenSource();
    const { result, rerender } = renderHook(({ on }) => useLiveFiring(on, source), {
      initialProps: { on: true },
    });
    expect(result.current).toBe('connecting');
    expect(runs).toHaveLength(1);
    const run = runs[0];
    if (!run) throw new Error('not started');
    act(() => {
      run.handlers.onOpen();
    });
    expect(result.current).toBe('live');
    act(() => {
      run.handlers.onEvent(
        finishedCall({
          seq: 1,
          tool: 'search',
          touched: [{ kind: 'note', vault: 'org', note: 'handbook.md' }],
        }),
      );
      // A call that names no place paints nothing.
      run.handlers.onEvent(finishedCall({ seq: 2, tool: 'status' }));
    });
    expect(heard).toEqual([
      {
        type: 'pulse',
        pulse: { kind: 'hit', places: [{ vault: 'org', note: 'handbook.md' }] },
      },
    ]);
    act(() => {
      run.handlers.onLost();
    });
    expect(result.current).toBe('lost');
    rerender({ on: false });
    expect(result.current).toBe('off');
    expect(run.signal.aborted).toBe(true);
    rerender({ on: true });
    expect(result.current).toBe('connecting');
    expect(runs).toHaveLength(2);
  });

  it('reads GET /api/events from now on, without the viewer’s own calls', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() => new Promise<Response>(() => undefined));
    vi.stubGlobal('fetch', fetch);
    const { unmount } = renderHook(() => useLiveFiring(true));
    await vi.waitFor(() => {
      expect(fetch).toHaveBeenCalled();
    });
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/events');
    expect(new Headers(init?.headers).get('Accept')).toBe('text/event-stream');
    unmount();
    expect(init?.signal?.aborted).toBe(true);
  });
});
