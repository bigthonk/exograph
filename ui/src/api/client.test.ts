import { describe, expect, it, vi } from 'vitest';

import { ApiError, createClient } from './client';
import { ERROR_STATUS, ROUTES, TOOLS } from './generated';

function respond(status: number, body: unknown) {
  return vi.fn<typeof fetch>(() =>
    Promise.resolve(
      new Response(typeof body === 'string' ? body : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    ),
  );
}

describe('the API client', () => {
  it('posts the arguments to /api/<tool> with the bearer token', async () => {
    const fetch = respond(200, { results: [] });
    const client = createClient({ getToken: () => 'exgui_abc', fetch });
    await expect(client.call('search', { query: 'pricing' })).resolves.toEqual({ results: [] });
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/search');
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe('{"query":"pricing"}');
    expect(init?.credentials).toBe('omit');
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer exgui_abc');
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
  });

  it('gets the session without a body', async () => {
    const fetch = respond(200, { api: 1 });
    const client = createClient({ getToken: () => null, fetch, baseUrl: 'http://127.0.0.1:4747' });
    await client.session();
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('http://127.0.0.1:4747/api/session');
    expect(init?.method).toBe('GET');
    expect(init?.body).toBeUndefined();
    expect(new Headers(init?.headers).has('Authorization')).toBe(false);
  });

  it('turns an error body into an ApiError with its code, field and status', async () => {
    const body = {
      error: { code: 'invalid_argument', message: 'limit is out of range', field: 'limit' },
    };
    const client = createClient({ getToken: () => 't', fetch: respond(400, body) });
    const error = await client.call('search', { query: 'x', limit: 0 }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 400,
      code: 'invalid_argument',
      field: 'limit',
      message: 'limit is out of range',
      body,
    });
  });

  it('reports 401 to onUnauthorized', async () => {
    const onUnauthorized = vi.fn();
    const client = createClient({
      getToken: () => 'old',
      onUnauthorized,
      fetch: respond(401, { error: { code: 'refused', message: 'unauthorized' } }),
    });
    const error = (await client.session().catch((e: unknown) => e)) as ApiError;
    expect(error.unauthorized).toBe(true);
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it('names a body that is not an error body by its status', async () => {
    const client = createClient({ getToken: () => 't', fetch: respond(502, '<html>bad gateway') });
    await expect(client.session()).rejects.toMatchObject({ status: 502, code: 'internal' });
  });

  it('reports a server it cannot reach as network', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() => Promise.reject(new TypeError('failed')));
    const client = createClient({ getToken: () => 't', fetch });
    await expect(client.session()).rejects.toMatchObject({ status: 0, code: 'network' });
  });

  it('passes an abort through untouched', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.reject(new DOMException('aborted', 'AbortError')),
    );
    const client = createClient({ getToken: () => 't', fetch });
    await expect(client.session()).rejects.toMatchObject({ name: 'AbortError' });
  });
});

describe('the generated contract', () => {
  it('routes the eight tools under /api/', () => {
    expect(TOOLS).toHaveLength(8);
    for (const tool of TOOLS) expect(ROUTES[tool]).toBe(`/api/${tool}`);
    expect(ROUTES.session).toBe('/api/session');
  });

  it('maps every error code to an HTTP status', () => {
    expect(ERROR_STATUS).toMatchObject({ invalid_argument: 400, not_found: 404, refused: 403 });
  });
});

describe('what the client refuses to take for an answer', () => {
  it('treats a 200 without JSON as a failure', async () => {
    for (const body of ['', '<html>proxy page</html>', '42', '[]', 'null']) {
      const client = createClient({ getToken: () => 't', fetch: respond(200, body) });
      await expect(client.session()).rejects.toMatchObject({ status: 200, code: 'internal' });
    }
  });

  it('tells onUnauthorized which token was refused', async () => {
    const onUnauthorized = vi.fn();
    const client = createClient({
      getToken: () => 'exgui_old',
      onUnauthorized,
      fetch: respond(401, { error: { code: 'refused', message: 'unauthorized' } }),
    });
    await client.session().catch(() => undefined);
    expect(onUnauthorized).toHaveBeenCalledWith('exgui_old');
  });
});
