import { describe, expect, it, vi } from 'vitest';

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

/** A stream that stays open until the fetch is aborted. */
function ongoingFetch() {
  return vi.fn<typeof globalThis.fetch>((_, init) =>
    Promise.resolve(
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(new TextEncoder().encode('id: ab-3\nevent: gap\ndata: {}\n\n'));
            init?.signal?.addEventListener('abort', () => {
              controller.close();
            });
          },
        }),
      ),
    ),
  );
}

describe('the events stream', () => {
  it('releases a hidden tab’s connection and resumes only while mounted and visible', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    function show(state: DocumentVisibilityState) {
      visibility.mockReturnValue(state);
      document.dispatchEvent(new Event('visibilitychange'));
    }
    const fetch = ongoingFetch();
    const source = createEventStream({ fetch, from: 'ab-2', own: true });
    const controller = new AbortController();
    const onLost = vi.fn();
    const onGap = vi.fn();
    try {
      source.start(
        { onEvent: vi.fn(), onReset: vi.fn(), onGap, onOpen: vi.fn(), onLost, onDenied: vi.fn() },
        controller.signal,
      );
      expect(fetch).not.toHaveBeenCalled();
      show('visible');
      await vi.waitFor(() => expect(onGap).toHaveBeenCalledOnce());
      expect(fetch.mock.calls[0]?.[0]).toBe('/api/events?from=ab-2&own=1');
      show('hidden');
      expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
      show('visible');
      await vi.waitFor(() => expect(onGap).toHaveBeenCalledTimes(2));
      expect(fetch.mock.calls[1]?.[0]).toBe('/api/events?own=1');
      expect(new Headers(fetch.mock.calls[1]?.[1]?.headers).get('Last-Event-ID')).toBe('ab-3');
      show('hidden');
      controller.abort();
      show('visible');
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(fetch).toHaveBeenCalledTimes(2);
      expect(onLost).not.toHaveBeenCalled();
    } finally {
      controller.abort();
      visibility.mockRestore();
    }
  });

  it('yields periodically without Web Locks, without reporting a lost stream', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', {});
    const fetch = ongoingFetch();
    const controller = new AbortController();
    const onLost = vi.fn();
    try {
      createEventStream({ fetch }).start(
        {
          onEvent: vi.fn(),
          onReset: vi.fn(),
          onGap: vi.fn(),
          onOpen: vi.fn(),
          onLost,
          onDenied: vi.fn(),
        },
        controller.signal,
      );
      await vi.advanceTimersByTimeAsync(6000);
      expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
      expect(new Headers(fetch.mock.calls[1]?.[1]?.headers).get('Last-Event-ID')).toBe('ab-3');
      expect(onLost).not.toHaveBeenCalled();
    } finally {
      controller.abort();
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
