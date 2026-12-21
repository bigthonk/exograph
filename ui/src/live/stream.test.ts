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

describe('the events stream', () => {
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
});
