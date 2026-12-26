import { describe, expect, it, vi } from 'vitest';

import { finishedCall } from './fixture';
import { createEventStream } from './stream';
import type { LiveEvent } from './types';

function sseBody(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

function tracePage(newest: string, seq: number) {
  const event = {
    seq,
    t: '2026-12-21T14:02:11.000Z',
    session: 's1',
    tool: 'search',
    ok: true,
    ms: 8,
  };
  return new Response(JSON.stringify({ events: [event], newest }));
}

describe('the events stream', () => {
  it('resumes from before hiding to receive gaps and distinguishes catch-up from new calls', async () => {
    vi.useFakeTimers();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    function show(state: DocumentVisibilityState) {
      visibility.mockReturnValue(state);
      document.dispatchEvent(new Event('visibilitychange'));
    }
    vi.stubGlobal('navigator', {
      locks: {
        request: (_name: string, _options: LockOptions, take: (lock: object) => Promise<unknown>) =>
          take({}),
      },
    });
    const fetch = vi.fn<typeof globalThis.fetch>((url, init) => {
      if (typeof url === 'string' && url.startsWith('/api/trace')) {
        return Promise.resolve(tracePage('ab-7', 7));
      }
      return Promise.resolve(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              const call = (seq: number) =>
                `id: ab-${seq}\nevent: call\ndata: ${JSON.stringify(finishedCall({ seq, tool: 'search' }))}\n\n`;
              const resumed = new Headers(init?.headers).has('Last-Event-ID');
              const frames = resumed
                ? 'id: ab-6\nevent: gap\ndata: {}\n\n' + call(7) + call(8)
                : call(3);
              controller.enqueue(new TextEncoder().encode(frames));
              init?.signal?.addEventListener('abort', () => {
                controller.close();
              });
            },
          }),
        ),
      );
    });
    const controller = new AbortController();
    const onLost = vi.fn();
    const onEvent = vi.fn();
    const onGap = vi.fn();
    try {
      createEventStream({ fetch, from: 'ab-2', own: true, coordinateTabs: true }).start(
        { onEvent, onReset: vi.fn(), onGap, onOpen: vi.fn(), onLost, onDenied: vi.fn() },
        controller.signal,
      );
      await vi.advanceTimersByTimeAsync(0);
      expect(fetch.mock.calls[0]?.[0]).toBe('/api/events?from=ab-2&own=1');
      show('hidden');
      expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
      await vi.advanceTimersByTimeAsync(60000);
      expect(fetch).toHaveBeenCalledTimes(1);
      show('visible');
      await vi.advanceTimersByTimeAsync(1000);
      expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ seq: 7 }), true);
      expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ seq: 8 }), false);
      expect(onGap).toHaveBeenCalledOnce();
      expect(fetch.mock.calls[2]?.[0]).toBe('/api/events?own=1');
      expect(new Headers(fetch.mock.calls[2]?.[1]?.headers).get('Last-Event-ID')).toBe('ab-3');
      show('hidden');
      await vi.advanceTimersByTimeAsync(0);
      controller.abort();
      show('visible');
      await vi.advanceTimersByTimeAsync(60000);
      expect(fetch).toHaveBeenCalledTimes(3);
      expect(onLost).not.toHaveBeenCalled();
    } finally {
      controller.abort();
      visibility.mockRestore();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it('uses finite trace pages without locks and switches to streaming without duplicate calls', async () => {
    vi.useFakeTimers();
    const request = vi.fn().mockRejectedValue(new Error('locks unavailable'));
    vi.stubGlobal('navigator', { locks: { request } });
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(tracePage('ab-3', 3))
      .mockResolvedValueOnce(tracePage('ab-3', 3))
      .mockResolvedValueOnce(tracePage('cd-1', 1))
      .mockResolvedValueOnce(new Response('', { status: 401 }));
    const controller = new AbortController();
    const onEvent = vi.fn();
    const onReset = vi.fn();
    const onDenied = vi.fn();
    const onLost = vi.fn();
    try {
      createEventStream({
        fetch,
        coordinateTabs: true,
        from: 'ab-2',
        getToken: () => 't',
        own: true,
      }).start(
        { onEvent, onReset, onGap: vi.fn(), onOpen: vi.fn(), onLost, onDenied },
        controller.signal,
      );
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetch).toHaveBeenCalledTimes(3);
      expect(fetch.mock.calls[0]?.[0]).toBe('/api/trace?limit=100&own=1');
      expect(new Headers(fetch.mock.calls[0]?.[1]?.headers).get('Authorization')).toBe('Bearer t');
      expect(onEvent).toHaveBeenCalledTimes(2);
      expect(onReset).toHaveBeenCalledOnce();
      request.mockImplementation(
        (_name: string, _options: LockOptions, take: (lock: object) => Promise<unknown>) =>
          take({}),
      );
      await vi.advanceTimersByTimeAsync(10000);
      expect(fetch).toHaveBeenCalledTimes(4);
      expect(fetch.mock.calls[3]?.[0]).toBe('/api/events?own=1');
      expect(new Headers(fetch.mock.calls[3]?.[1]?.headers).get('Last-Event-ID')).toBe('cd-1');
      expect(onDenied).toHaveBeenCalledWith('unauthorized', 't');
      expect(onLost).not.toHaveBeenCalled();
    } finally {
      controller.abort();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it('looks past a short page before declaring a gap in the trace', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', {});
    const short = () =>
      new Response(JSON.stringify({ events: [], newest: 'ab-150', older: 'ab-51' }));
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(short())
      .mockResolvedValueOnce(tracePage('ab-150', 150))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ events: [], newest: 'ab-1200', older: 'ab-1101' })),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ events: [], newest: 'ab-1200', older: 'ab-201' })),
      );
    const controller = new AbortController();
    const onGap = vi.fn();
    const onEvent = vi.fn();
    try {
      createEventStream({ fetch, coordinateTabs: true, from: 'ab-1' }).start(
        { onEvent, onReset: vi.fn(), onGap, onOpen: vi.fn(), onLost: vi.fn(), onDenied: vi.fn() },
        controller.signal,
      );
      await vi.advanceTimersByTimeAsync(0);
      expect(fetch.mock.calls[1]?.[0]).toBe('/api/trace?limit=1000');
      expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ cursor: 'ab-150' }), false);
      expect(onGap).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1000);
      expect(onGap).toHaveBeenCalledOnce();
    } finally {
      controller.abort();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it('treats calls as history if a tab hides and returns between two polls', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', {});
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(tracePage('ab-3', 3))
      .mockResolvedValueOnce(tracePage('ab-4', 4));
    const controller = new AbortController();
    const onEvent = vi.fn();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    try {
      createEventStream({ fetch, coordinateTabs: true, from: 'ab-2' }).start(
        {
          onEvent,
          onReset: vi.fn(),
          onGap: vi.fn(),
          onOpen: vi.fn(),
          onLost: vi.fn(),
          onDenied: vi.fn(),
        },
        controller.signal,
      );
      await vi.advanceTimersByTimeAsync(0);
      visibility.mockReturnValue('hidden');
      document.dispatchEvent(new Event('visibilitychange'));
      visibility.mockReturnValue('visible');
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(1000);
      expect(onEvent).toHaveBeenNthCalledWith(1, expect.objectContaining({ seq: 3 }), false);
      expect(onEvent).toHaveBeenNthCalledWith(2, expect.objectContaining({ seq: 4 }), true);
    } finally {
      controller.abort();
      visibility.mockRestore();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it('reads GET /api/events with fetch and Authorization, not EventSource', async () => {
    const event = {
      seq: 1,
      t: '2026-12-21T14:02:11.000Z',
      session: 's1',
      tool: 'search',
      ok: true,
      ms: 8,
    };
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(
        new Response(
          sseBody([
            'retry: 1000\n: exograph live activity\n\n',
            `id: ab-1\nevent: call\ndata: ${JSON.stringify(event)}\n\n`,
          ]),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        ),
      ),
    );
    const seen: LiveEvent[] = [];
    const source = createEventStream({
      fetch,
      getToken: () => 'exgui_test',
    });
    const controller = new AbortController();
    source.start(
      {
        onEvent: (e) => {
          seen.push(e);
        },
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => undefined,
        onDenied: () => undefined,
      },
      controller.signal,
    );
    await vi.waitFor(() => {
      expect(seen).toHaveLength(1);
    });
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/events?from=oldest');
    expect(init?.method).toBe('GET');
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer exgui_test');
    expect(new Headers(init?.headers).get('Accept')).toBe('text/event-stream');
    expect(seen[0]?.tool).toBe('search');
    controller.abort();
  });

  it('treats a denied frame as a lost credential', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(
        new Response(
          sseBody([
            'event: denied\ndata: {"error":{"code":"refused","message":"unauthorized"}}\n\n',
          ]),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        ),
      ),
    );
    let denied = '';
    const source = createEventStream({ fetch, getToken: () => 't' });
    const controller = new AbortController();
    source.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => undefined,
        onDenied: (message) => {
          denied = message;
        },
      },
      controller.signal,
    );
    await vi.waitFor(() => {
      expect(denied).toBe('unauthorized');
    });
    controller.abort();
  });

  it('resumes with Last-Event-ID after the stream ends', async () => {
    const event = {
      seq: 1,
      t: '2026-12-21T14:02:11.000Z',
      session: 's1',
      tool: 'search',
      ok: true,
      ms: 8,
    };
    let calls = 0;
    const fetch = vi.fn<typeof globalThis.fetch>(() => {
      calls += 1;
      const body =
        calls === 1
          ? sseBody([`id: ab-1\nevent: call\ndata: ${JSON.stringify(event)}\n\n`])
          : sseBody([]);
      return Promise.resolve(
        new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
      );
    });
    const source = createEventStream({ fetch, getToken: () => 't' });
    const controller = new AbortController();
    source.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => undefined,
        onDenied: () => undefined,
      },
      controller.signal,
    );
    await vi.waitFor(
      () => {
        expect(fetch.mock.calls.length).toBeGreaterThan(1);
      },
      { timeout: 3000 },
    );
    const second = fetch.mock.calls[1]?.[1];
    expect(new Headers(second?.headers).get('Last-Event-ID')).toBe('ab-1');
    controller.abort();
  });

  it('continues from a newest cursor with from=', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(
        new Response(sseBody([]), {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
      ),
    );
    const source = createEventStream({ fetch, getToken: () => 't', from: 'ab-2' });
    const controller = new AbortController();
    source.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => undefined,
        onDenied: () => undefined,
      },
      controller.signal,
    );
    await vi.waitFor(() => {
      expect(fetch).toHaveBeenCalled();
    });
    expect(fetch.mock.calls[0]?.[0]).toBe('/api/events?from=ab-2');
    controller.abort();
  });

  it('signs out on 401 and treats 403 as a lost stream', async () => {
    const denied: string[] = [];
    let lost = 0;
    const fetch401 = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(new Response('', { status: 401 })),
    );
    const source401 = createEventStream({ fetch: fetch401, getToken: () => 't' });
    const first = new AbortController();
    source401.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => {
          lost += 1;
        },
        onDenied: (message) => {
          denied.push(message);
        },
      },
      first.signal,
    );
    await vi.waitFor(() => {
      expect(denied).toEqual(['unauthorized']);
    });
    first.abort();

    const fetch403 = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(new Response('', { status: 403 })),
    );
    const source403 = createEventStream({ fetch: fetch403, getToken: () => 't' });
    const second = new AbortController();
    source403.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => {
          lost += 1;
        },
        onDenied: (message) => {
          denied.push(message);
        },
      },
      second.signal,
    );
    await vi.waitFor(() => {
      expect(lost).toBe(1);
    });
    expect(denied).toEqual(['unauthorized']);
    second.abort();
  });

  it('retries a dropped stream after 1s', async () => {
    vi.useFakeTimers();
    let calls = 0;
    const fetch = vi.fn<typeof globalThis.fetch>(() => {
      calls += 1;
      if (calls === 1) return Promise.reject(new TypeError('network'));
      return Promise.resolve(
        new Response(sseBody([]), {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
      );
    });
    const source = createEventStream({ fetch, getToken: () => 't' });
    const controller = new AbortController();
    source.start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => undefined,
        onLost: () => undefined,
        onDenied: () => undefined,
      },
      controller.signal,
    );
    await vi.waitFor(() => {
      expect(calls).toBe(1);
    });
    await vi.advanceTimersByTimeAsync(999);
    expect(calls).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    await vi.waitFor(() => {
      expect(calls).toBe(2);
    });
    controller.abort();
    vi.useRealTimers();
  });
});
