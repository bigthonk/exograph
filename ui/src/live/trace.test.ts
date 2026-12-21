import { describe, expect, it, vi } from 'vitest';

import { fetchTracePage, parseTracePage } from './trace';

const EVENT = {
  seq: 2,
  t: '2026-12-21T14:02:12.000Z',
  session: 's1',
  tool: 'read',
  ok: true,
  ms: 9,
  transport: 'stdio',
};

describe('a trace page', () => {
  it('reads newest-first events and the newest cursor', () => {
    const page = parseTracePage({
      events: [EVENT],
      newest: 'ab-2',
      older: 'ab-1',
    });
    expect(page?.events).toHaveLength(1);
    expect(page?.events[0]?.tool).toBe('read');
    expect(page?.newest).toBe('ab-2');
    expect(page?.older).toBe('ab-1');
  });

  it('loads GET /api/trace with Authorization', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(
        new Response(JSON.stringify({ events: [EVENT], newest: 'ab-2' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    const result = await fetchTracePage({ fetch, getToken: () => 'exgui_test', own: true });
    expect(result.kind).toBe('page');
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/trace?limit=100&own=1');
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer exgui_test');
  });

  it('treats 404 as a missing route and 401 as denied', async () => {
    const missing = await fetchTracePage({
      fetch: () => Promise.resolve(new Response('', { status: 404 })),
      getToken: () => 't',
    });
    expect(missing.kind).toBe('missing');
    const denied = await fetchTracePage({
      fetch: () => Promise.resolve(new Response('', { status: 401 })),
      getToken: () => 't',
    });
    expect(denied.kind).toBe('denied');
    if (denied.kind === 'denied') expect(denied.token).toBe('t');
    const refused = await fetchTracePage({
      fetch: () => Promise.resolve(new Response('', { status: 403 })),
      getToken: () => 't',
    });
    expect(refused.kind).toBe('refused');
    if (refused.kind === 'refused') expect(refused.message).toBe('Live connection lost');
  });

  it('treats a body cut off mid-read as a lost connection, so the drawer retries', async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{"events": ['));
        controller.error(new TypeError('network error'));
      },
    });
    const result = await fetchTracePage({
      fetch: () => Promise.resolve(new Response(body, { status: 200 })),
      getToken: () => 't',
    });
    expect(result.kind).toBe('lost');
  });

  it('still passes an abort through', async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      fetchTracePage({
        fetch: (_url, init) =>
          init?.signal?.aborted
            ? Promise.reject(new DOMException('aborted', 'AbortError'))
            : Promise.resolve(new Response('{}')),
        getToken: () => 't',
        signal: controller.signal,
      }),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('shows the server sentence for a 403 that has one', async () => {
    const refused = await fetchTracePage({
      fetch: () =>
        Promise.resolve(
          new Response(
            JSON.stringify({ error: { code: 'forbidden', message: 'This tab may not watch.' } }),
            { status: 403, headers: { 'Content-Type': 'application/json' } },
          ),
        ),
      getToken: () => 't',
    });
    expect(refused).toEqual({ kind: 'refused', message: 'This tab may not watch.' });
  });
});
