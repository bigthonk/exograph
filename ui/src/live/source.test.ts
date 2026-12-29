import { afterEach, describe, expect, it, vi } from 'vitest';

import { createLiveSource, liveBackendServed, resolveLiveSource, UNAVAILABLE } from './source';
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

const OLDER = {
  seq: 1,
  t: '2026-12-21T14:02:11.000Z',
  session: 's1',
  tool: 'search',
  ok: true,
  ms: 8,
  transport: 'stdio',
};

const NEWER = {
  seq: 2,
  t: '2026-12-21T14:02:12.000Z',
  session: 's1',
  tool: 'read',
  ok: true,
  ms: 9,
  transport: 'stdio',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the live source', () => {
  it('loads GET /api/trace once that route is in the contract', async () => {
    expect(liveBackendServed({ session: '/api/session' })).toBe(false);
    expect(liveBackendServed({ trace: '/api/trace' })).toBe(true);
    expect(liveBackendServed()).toBe(true);
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(
        new Response(JSON.stringify({ events: [], newest: 'ab-0' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    vi.stubGlobal('fetch', fetch);
    const source = resolveLiveSource();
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
    const first = fetch.mock.calls[0]?.[0];
    const url = typeof first === 'string' ? first : first instanceof URL ? first.href : first?.url;
    expect(url).toBe('/api/trace?limit=100');
    controller.abort();
  });

  it('loads the trace page oldest first, then continues from the newest cursor', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>((url) => {
      const path = typeof url === 'string' ? url : url instanceof URL ? url.href : url.url;
      if (path.startsWith('/api/trace')) {
        return Promise.resolve(
          new Response(JSON.stringify({ events: [NEWER, OLDER], newest: 'ab-2' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(
        new Response(
          sseBody([
            `id: ab-3\nevent: call\ndata: ${JSON.stringify({ ...NEWER, seq: 3, tool: 'links' })}\n\n`,
          ]),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        ),
      );
    });
    const seen: LiveEvent[] = [];
    const source = createLiveSource({ fetch, getToken: () => 'exgui_test' });
    const controller = new AbortController();
    source.start(
      {
        onEvent: (event) => {
          seen.push(event);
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
      expect(seen.map((event) => event.tool)).toEqual(['search', 'read', 'links']);
    });
    const urls = fetch.mock.calls.map(([url]) =>
      typeof url === 'string' ? url : url instanceof URL ? url.href : url.url,
    );
    expect(urls[0]).toBe('/api/trace?limit=100');
    expect(urls[1]).toBe('/api/events?from=ab-2');
    controller.abort();
  });

  it.each([
    { answer: 'a 404', status: 404, opens: false },
    { answer: 'a page without calls', status: 200, opens: true },
  ])('takes $answer for an open trace: $opens', async ({ status, opens }) => {
    const fetch = vi.fn<typeof globalThis.fetch>((url) => {
      const path = typeof url === 'string' ? url : url instanceof URL ? url.href : url.url;
      if (!path.startsWith('/api/trace')) return new Promise(() => undefined);
      return Promise.resolve(
        status === 200 ? Response.json({ events: [] }) : new Response('', { status }),
      );
    });
    const onOpen = vi.fn();
    const onLost = vi.fn();
    const controller = new AbortController();
    createLiveSource({ fetch, getToken: () => 'exgui_test' }).start(
      {
        onEvent: () => undefined,
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen,
        onLost,
        onDenied: () => undefined,
      },
      controller.signal,
    );
    await vi.waitFor(() => {
      expect(onOpen.mock.calls.length + onLost.mock.calls.length).toBeGreaterThan(0);
    });
    // Whatever was asked for next has been by now.
    await new Promise((done) => setTimeout(done, 20));
    controller.abort();
    if (opens) {
      expect(onOpen).toHaveBeenCalled();
      expect(onLost).not.toHaveBeenCalled();
      return;
    }
    // No history and no stream: the trace ends as after a refusal, and says so.
    expect(onOpen).not.toHaveBeenCalled();
    expect(onLost.mock.calls).toEqual([[UNAVAILABLE, true]]);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
