// What the trace says of itself to the views beside it: each change in the turn it
// happens, before the calls that follow it.

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { subscribeActivity } from '../atlas/presentation/stream';
import { subscribeLiveEvents } from './bus';
import { createFixtureSource, finishedCall, FIXTURE_EVENTS, FIXTURE_SESSION } from './fixture';
import { readLiveState, subscribeLiveState, useLiveState } from './state';
import type { LiveSource, StreamHandlers } from './types';
import { useLiveTrace } from './useLiveTrace';

const IDLE = { status: 'idle', session: null, showOwn: false, replaying: false };

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

/** What was heard, calls and changes in one list. */
function listen() {
  const heard: string[] = [];
  const stops = [
    subscribeLiveEvents((event, { replayed }) => {
      heard.push(`${replayed ? 'replayed' : 'live'} ${event.tool}`);
    }),
    subscribeLiveState((now, before) => {
      if (now.status !== before.status) heard.push(now.status);
      if (now.session !== before.session) heard.push(`session ${now.session ?? 'latest'}`);
      if (now.replaying !== before.replaying) heard.push(now.replaying ? 'replay' : 'replay over');
      if (now.stopped !== before.stopped) heard.push('stopped');
    }),
  ];
  return {
    heard,
    stop: () => {
      for (const stop of stops) stop();
    },
  };
}

describe('the state of the trace', () => {
  it('lists calls missed while hidden without waking the atlas or announcing them', () => {
    const activity = vi.fn();
    const release = subscribeActivity(activity);
    const { heard, stop } = listen();
    const source: LiveSource = {
      start(handlers) {
        handlers.onOpen();
        handlers.onEvent(finishedCall({ seq: 1, tool: 'read' }), true);
      },
    };
    try {
      const { result } = renderHook(() => useLiveTrace(source));
      expect(result.current.latest?.tool).toBe('read');
      expect(result.current.announcement).toBe('');
      expect(activity).not.toHaveBeenCalled();
      expect(heard).not.toContain('live read');
    } finally {
      stop();
      release();
    }
  });

  it('says it is live before the first call, and idle when the trace is gone', () => {
    const { heard, stop } = listen();
    const source = createFixtureSource({ events: FIXTURE_EVENTS.slice(0, 1), delayMs: 10 });
    const { unmount } = renderHook(() => useLiveTrace(source));
    expect(readLiveState().status).toBe('connecting');
    act(() => {
      vi.advanceTimersByTime(10);
    });
    expect(heard).toEqual(['connecting', 'live', 'live search']);
    unmount();
    expect(readLiveState()).toMatchObject(IDLE);
    stop();
  });

  it('restarts an independent trace on a new viewer and ignores the old source', () => {
    const streams: { handlers: StreamHandlers; signal: AbortSignal }[] = [];
    const source: LiveSource = {
      start(handlers, signal) {
        streams.push({ handlers, signal });
        handlers.onOpen();
      },
    };
    const { result, rerender } = renderHook((actor: string) => useLiveTrace(source, [actor]), {
      initialProps: 'person:alice',
    });
    act(() => {
      result.current.setShowOwn(true);
      result.current.setPaused(true);
    });
    const first = streams[1];
    if (!first) throw new Error('No live stream');
    act(() => {
      for (const event of FIXTURE_EVENTS) first.handlers.onEvent(event);
    });
    act(() => {
      result.current.setSession(FIXTURE_SESSION);
      result.current.replay();
    });
    rerender('person:bob');
    expect(first.signal.aborted).toBe(true);
    expect(streams).toHaveLength(3);
    act(() => {
      first.handlers.onEvent(finishedCall({ seq: 81, tool: 'read' }));
      vi.advanceTimersByTime(5000);
    });
    expect(result.current).toMatchObject({
      showOwn: false,
      paused: false,
      events: [],
      listed: [],
      visible: [],
      sessions: [],
      latest: undefined,
      announcement: '',
      session: null,
      sessionChosen: false,
      replaying: false,
    });
  });

  it('says a stream was lost, or refused', () => {
    let handlers: StreamHandlers | undefined;
    const source: LiveSource = {
      start: (next) => {
        handlers = next;
      },
    };
    const { unmount } = renderHook(() => useLiveTrace(source));
    act(() => handlers?.onOpen());
    act(() => handlers?.onLost());
    expect(readLiveState().status).toBe('lost');
    act(() => handlers?.onDenied('Not signed in.'));
    expect(readLiveState().status).toBe('denied');
    unmount();
  });

  it('follows the session chosen, and whose calls are shown', () => {
    const source = createFixtureSource({ events: FIXTURE_EVENTS, delayMs: 1, gapMs: 1 });
    const { result, unmount } = renderHook(() => ({
      trace: useLiveTrace(source),
      state: useLiveState(),
    }));
    act(() => {
      vi.advanceTimersByTime(100);
    });
    act(() => {
      result.current.trace.setSession(FIXTURE_SESSION);
    });
    expect(result.current.state.session).toBe(FIXTURE_SESSION);
    act(() => {
      result.current.trace.setSession(null);
      result.current.trace.setShowOwn(true);
    });
    expect(result.current.state).toMatchObject({ session: null, showOwn: true });
    unmount();
  });

  it('tells a replay that ends from one that is stopped, before a new one starts', () => {
    const source = createFixtureSource({
      events: [finishedCall({ seq: 1, tool: 'read' }), finishedCall({ seq: 2, tool: 'search' })],
      delayMs: 1,
      gapMs: 1,
    });
    const { result, unmount } = renderHook(() => useLiveTrace(source));
    act(() => {
      vi.advanceTimersByTime(100);
    });
    const { heard, stop } = listen();
    act(() => {
      result.current.replay();
    });
    act(() => {
      vi.advanceTimersByTime(5_000);
    });
    expect(heard).toEqual(['replay', 'replayed read', 'replayed search', 'replay over']);
    heard.length = 0;
    act(() => {
      result.current.replay();
    });
    act(() => {
      result.current.replay();
    });
    expect(heard.slice(0, 5)).toEqual([
      'replay',
      'replayed read',
      'replay over',
      'stopped',
      'replay',
    ]);
    act(() => {
      result.current.stopReplay();
    });
    expect(heard.slice(-2)).toEqual(['replay over', 'stopped']);
    stop();
    unmount();
  });
});
