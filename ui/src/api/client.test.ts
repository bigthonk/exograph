import { describe, expect, it, vi } from 'vitest';

import {
  canonicalReviewerChain,
  isCaseChecksum,
  isCaseHandle,
  isCaseVerdict,
  isReviewRequestId,
  newReviewRequestId,
} from './cases';
import {
  ApiError,
  SESSION_HEADER,
  createClient,
  MAX_RETRY_AFTER,
  parseRetryAfter,
  type CallOptions,
} from './client';
import { ERROR_STATUS, GET_ROUTES, ROUTES, TOOLS } from './generated';

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return vi.fn<typeof fetch>(() =>
    Promise.resolve(
      new Response(typeof body === 'string' ? body : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json', ...headers },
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

  it('accepts only a root marker from the session response header', async () => {
    const rootId = 'a'.repeat(32);
    for (const marker of [rootId, '', 'invalid', rootId.toUpperCase()]) {
      const fetch = respond(200, { api: 1, rootId }, { 'Exograph-Root-Id': marker });
      const client = createClient({ getToken: () => 't', fetch });
      expect((await client.session()).rootId).toBe(marker === rootId ? rootId : null);
    }
  });

  it('checks every bound route and refuses a late answer after a token change', async () => {
    let token = 'restored';
    const fetch = respond(200, { session: 'write' });
    const accept = vi.fn(() => true);
    const dialog = new AbortController();
    const client = createClient({
      getToken: () => token,
      fetch,
      binding: { token, signal: dialog.signal, accept },
    });
    const cases = client.cases;
    if (!cases) throw new Error('missing cases client');
    const requests = () => [
      client.session(),
      client.openSession(),
      client.closeSession('write'),
      client.call('search', { query: 'draft' }),
      client.get('graph', { vault: 'draft' }),
      client.post('review_draft', { vault: 'a', note: 'draft', line_id: 'line' }),
      cases.listCases({ cursor: 'draft' }),
      cases.readCase('draft'),
      cases.readReviews('draft'),
      cases.submitReview({
        event: 'draft',
        candidate: 'one',
        verdict: 'retain',
        evidence: 'source',
        request_id: 'id',
      }),
    ];
    const pending = requests();
    const paths = () => fetch.mock.calls.map(([url]) => url);
    expect(paths()).toEqual(pending.map(() => '/api/session'));
    token = 'different';
    for (const result of await Promise.allSettled(pending)) {
      expect(result).toMatchObject({ status: 'rejected', reason: { code: 'refused' } });
    }
    expect(accept).not.toHaveBeenCalled();
    await Promise.allSettled(requests());
    expect(paths()).toEqual(pending.map(() => '/api/session'));

    token = 'restored';
    fetch.mockClear();
    await Promise.all(requests());
    expect(accept).toHaveBeenCalledTimes(pending.length);
    expect(fetch).toHaveBeenCalledTimes(2 * pending.length - 1);
    for (const [, init] of fetch.mock.calls) {
      expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer restored');
    }
  });

  it('checks the sign-in again at dispatch even after accepting the session answer', async () => {
    let token = 'restored';
    const fetch = respond(200, {});
    const client = createClient({
      getToken: () => token,
      fetch,
      binding: {
        token,
        signal: new AbortController().signal,
        accept: () => {
          // Sign-in runs before the awaiting request continues.
          queueMicrotask(() => {
            token = 'next';
          });
          return true;
        },
      },
    });
    await expect(client.call('search', { query: 'draft' })).rejects.toMatchObject({
      code: 'refused',
    });
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/session']);
  });

  it('ignores late replies after the caller or the restored dialog cancels', async () => {
    for (const cancel of ['caller', 'dialog']) {
      const dialog = new AbortController();
      const caller = new AbortController();
      const onUnauthorized = vi.fn();
      const accept = vi.fn(() => true);
      const fetch = respond(401, {});
      const client = createClient({
        getToken: () => 'same',
        fetch,
        onUnauthorized,
        binding: { token: 'same', signal: dialog.signal, accept },
      });
      const request = client.call('search', { query: 'draft' }, { signal: caller.signal });
      (cancel === 'caller' ? caller : dialog).abort();
      expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
      await expect(request).rejects.toMatchObject({ code: 'refused' });
      expect(onUnauthorized).not.toHaveBeenCalled();
      expect(accept).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledTimes(1);
    }
  });

  it('gets the session without a body', async () => {
    const fetch = respond(200, { api: 1 });
    const client = createClient({ getToken: () => null, fetch, baseUrl: 'http://127.0.0.1:4747' });
    await client.session();
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('http://127.0.0.1:4747/api/session');
    expect(new Headers(init?.headers).get('Exograph-Root-Id')).toBe('request');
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

describe('the read routes', () => {
  it('gets /api/<route> with the query in the query string, the token and no body', async () => {
    const fetch = respond(200, { total: 0, items: [], more: false });
    const client = createClient({ getToken: () => 'exgui_abc', fetch });
    await expect(client.get('review', { kind: 'drift', limit: 20 })).resolves.toEqual({
      total: 0,
      items: [],
      more: false,
    });
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/review?kind=drift&limit=20');
    expect(init?.method).toBe('GET');
    expect(init?.body).toBeUndefined();
    expect(init?.credentials).toBe('omit');
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer exgui_abc');
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false);
  });

  it('encodes each value and leaves out the ones not given', async () => {
    const fetch = respond(200, { vaults: [], reefs: [], edges: [], ticks: [], more: false });
    const client = createClient({ getToken: () => 't', fetch });
    await client.get('graph', { vault: 'team/platform', folder: 'a b&c' });
    await client.get('graph');
    await client.get('graph', { vault: '', cursor: 'eyJ2Ijox+/=' });
    const urls = fetch.mock.calls.map(([url]) => url);
    expect(urls).toEqual([
      '/api/graph?vault=team%2Fplatform&folder=a+b%26c',
      '/api/graph',
      '/api/graph?cursor=eyJ2Ijox%2B%2F%3D',
    ]);
  });

  it('pages the trace with a cursor, a limit and own', async () => {
    const page = { events: [], older: '00ff00ff00ff00ff-40', newest: '00ff00ff00ff00ff-90' };
    const fetch = respond(200, page);
    const client = createClient({ getToken: () => 'exgui_abc', fetch });
    await expect(
      client.get('trace', { before: '00ff00ff00ff00ff-41', limit: 20, own: '1' }),
    ).resolves.toEqual(page);
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe('/api/trace?before=00ff00ff00ff00ff-41&limit=20&own=1');
    expect(init?.method).toBe('GET');
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer exgui_abc');
  });

  it('turns an error body into an ApiError and reports 401, as call does', async () => {
    const body = { error: { code: 'not_found', message: 'no vault "x" that you can read' } };
    const client = createClient({ getToken: () => 't', fetch: respond(404, body) });
    await expect(client.get('graph', { vault: 'x' })).rejects.toMatchObject({
      status: 404,
      code: 'not_found',
      body,
    });
    const onUnauthorized = vi.fn();
    const refused = createClient({
      getToken: () => 'exgui_old',
      onUnauthorized,
      fetch: respond(401, { error: { code: 'refused', message: 'unauthorized' } }),
    });
    const error = (await refused.get('review').catch((e: unknown) => e)) as ApiError;
    expect(error.unauthorized).toBe(true);
    expect(onUnauthorized).toHaveBeenCalledWith('exgui_old');
  });

  it('passes the signal on and an abort through untouched', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.reject(new DOMException('aborted', 'AbortError')),
    );
    const client = createClient({ getToken: () => 't', fetch });
    const controller = new AbortController();
    await expect(client.get('review', {}, { signal: controller.signal })).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch.mock.calls[0]?.[1]?.signal).toBe(controller.signal);
  });

  it('are the routes with a query in the contract, each under /api/', () => {
    expect([...GET_ROUTES]).toEqual(['graph', 'review', 'activity', 'trace']);
    for (const route of GET_ROUTES) expect(ROUTES[route]).toBe(`/api/${route}`);
  });
});

describe('write sessions', () => {
  const id = '0123456789abcdef0123456789abcdef';

  it('opens one with POST /api/session/new and {}, and answers its id', async () => {
    const fetch = respond(200, { session: id });
    const client = createClient({ getToken: () => 'exgui_abc', fetch });
    await expect(client.openSession()).resolves.toBe(id);
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe(ROUTES.session_new);
    expect(url).toBe('/api/session/new');
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe('{}');
    const headers = new Headers(init?.headers);
    expect(headers.get('Authorization')).toBe('Bearer exgui_abc');
    expect(headers.get('Content-Type')).toBe('application/json');
    expect(headers.has(SESSION_HEADER)).toBe(false);
  });

  it('is an ApiError when the server opens none', async () => {
    const full = createClient({
      getToken: () => 't',
      fetch: respond(429, { error: { code: 'refused', message: 'too many write sessions' } }),
    });
    await expect(full.openSession()).rejects.toMatchObject({ status: 429, code: 'refused' });
    const empty = createClient({ getToken: () => 't', fetch: respond(200, {}) });
    await expect(empty.openSession()).rejects.toMatchObject({ code: 'internal' });
  });

  it('runs a tool call in the session the call names, with the Exograph-Session header', async () => {
    const fetch = respond(200, { note: 'n.md' });
    const client = createClient({ getToken: () => 't', fetch });
    await client.call('read', { note: 'n.md' }, { session: id });
    await client.call('read', { note: 'n.md' });
    const [inIt, without] = fetch.mock.calls.map(([, init]) => new Headers(init?.headers));
    expect(SESSION_HEADER).toBe('Exograph-Session');
    expect(inIt?.get('Exograph-Session')).toBe(id);
    expect(without?.has('Exograph-Session')).toBe(false);
  });

  it('sends no session to the other routes', async () => {
    const fetch = respond(200, {});
    const client = createClient({ getToken: () => 't', fetch });
    const options = { session: id } as CallOptions;
    await client.get('review', {}, options);
    await client.session(options);
    for (const [, init] of fetch.mock.calls) {
      expect(new Headers(init?.headers).has(SESSION_HEADER)).toBe(false);
    }
  });

  it('closes one with DELETE /api/session/<id> and no body', async () => {
    const fetch = respond(200, {});
    const client = createClient({ getToken: () => 't', fetch });
    await expect(client.closeSession(id)).resolves.toBeUndefined();
    await client.closeSession('a/b c');
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe(`/api/session/${id}`);
    expect(init?.method).toBe('DELETE');
    expect(init?.body).toBeUndefined();
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false);
    expect(fetch.mock.calls[1]?.[0]).toBe('/api/session/a%2Fb%20c');
  });

  it('resolves closing one that has ended, and fails on anything else', async () => {
    const gone = createClient({
      getToken: () => 't',
      fetch: respond(404, { error: { code: 'not_found', message: 'no write session' } }),
    });
    await expect(gone.closeSession(id)).resolves.toBeUndefined();
    const onUnauthorized = vi.fn();
    const refused = createClient({
      getToken: () => 'exgui_old',
      onUnauthorized,
      fetch: respond(401, { error: { code: 'refused', message: 'unauthorized' } }),
    });
    await expect(refused.closeSession(id)).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledWith('exgui_old');
    const down = createClient({ getToken: () => 't', fetch: respond(503, 'unavailable') });
    await expect(down.closeSession(id)).rejects.toMatchObject({ status: 503, code: 'internal' });
  });
});

describe('Retry-After', () => {
  const NOW = Date.parse('2026-12-21T10:00:00Z');

  it('reads delta-seconds', () => {
    expect(parseRetryAfter('120', NOW)).toBe(120);
    expect(parseRetryAfter(' 0 ', NOW)).toBe(0);
  });

  it('reads each form of an HTTP-date as the seconds until then, rounded up', () => {
    expect(parseRetryAfter('Mon, 21 Dec 2026 10:00:30 GMT', NOW)).toBe(30);
    expect(parseRetryAfter('Monday, 21-Dec-26 10:01:00 GMT', NOW)).toBe(60);
    expect(parseRetryAfter('Mon Dec 21 10:00:05 2026', NOW)).toBe(5);
    expect(parseRetryAfter('Tue Dec  1 10:00:05 2026', Date.parse('2026-12-01T10:00:00Z'))).toBe(5);
    expect(parseRetryAfter('Mon, 21 Dec 2026 10:00:00 GMT', NOW - 500)).toBe(1);
  });

  it('reads every HTTP-date as GMT, whatever the local zone', () => {
    vi.stubEnv('TZ', 'America/Los_Angeles');
    try {
      // A local reading of a zoneless asctime date would be 8 hours off here.
      expect(new Date(NOW).getHours()).toBe(2);
      expect(parseRetryAfter('Mon Dec 21 10:00:05 2026', NOW)).toBe(5);
      expect(parseRetryAfter('Mon, 21 Dec 2026 10:00:05 GMT', NOW)).toBe(5);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('reads a two-digit year as RFC 9110 says: not more than 50 years ahead', () => {
    // 76 is 2076, 50 years ahead, so still to come (and capped at a day); 77 would be 51
    // ahead, so it is 1977 and long past.
    expect(parseRetryAfter('Monday, 21-Dec-76 10:00:00 GMT', NOW)).toBe(MAX_RETRY_AFTER);
    expect(parseRetryAfter('Tuesday, 21-Dec-77 10:00:00 GMT', NOW)).toBe(0);
    // Near enough to read the exact wait: 26 is this year.
    expect(parseRetryAfter('Monday, 21-Dec-26 10:00:09 GMT', NOW)).toBe(9);
  });

  it('refuses a day the month does not have', () => {
    expect(parseRetryAfter('Wed, 31 Feb 2027 10:00:00 GMT', NOW)).toBeUndefined();
  });

  it('takes at most a day, so a timer can always hold it', () => {
    expect(parseRetryAfter('3000000', NOW)).toBe(MAX_RETRY_AFTER);
    expect(parseRetryAfter('9'.repeat(20), NOW)).toBe(MAX_RETRY_AFTER);
    expect(parseRetryAfter('9'.repeat(400), NOW)).toBe(MAX_RETRY_AFTER);
    expect(parseRetryAfter('Fri, 21 Dec 2029 10:00:00 GMT', NOW)).toBe(MAX_RETRY_AFTER);
    expect(MAX_RETRY_AFTER * 1000).toBeLessThan(2 ** 31 - 1);
  });

  it('takes a date already past as no wait', () => {
    expect(parseRetryAfter('Sun, 20 Dec 2026 10:00:00 GMT', NOW)).toBe(0);
  });

  it('ignores what is not delta-seconds or an HTTP-date', () => {
    for (const header of [
      null,
      undefined,
      '',
      '-5',
      '1.5',
      '2026-12-21',
      'soon',
      'Mon, 21 Dec 2026 10:00:05 UTC',
      'Mon, 21 Foo 2026 10:00:05 GMT',
      'Mon, 21 Dec 2026 25:00:05 GMT',
    ]) {
      expect(parseRetryAfter(header, NOW)).toBeUndefined();
    }
  });

  it('puts the wait of a 429 and a 503 on the ApiError, from a call and from a get', async () => {
    const body = { error: { code: 'refused', message: 'Too many failed tokens.' } };
    const limited = createClient({
      getToken: () => 't',
      fetch: respond(429, body, { 'Retry-After': '42' }),
    });
    const error = await limited.call('search', { query: 'x' }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 429, code: 'refused', retryAfter: 42 });

    const busy = createClient({
      getToken: () => 't',
      fetch: respond(503, 'Service Unavailable', { 'Retry-After': '7' }),
    });
    const got = await busy.get('graph', {}).catch((e: unknown) => e);
    expect(got).toMatchObject({ status: 503, code: 'internal', retryAfter: 7 });
  });

  it('leaves the wait out when the server gives none, and for any other status', async () => {
    const body = { error: { code: 'refused', message: 'No.' } };
    const none = createClient({ getToken: () => 't', fetch: respond(429, body) });
    expect(await none.call('search', { query: 'x' }).catch((e: unknown) => e)).toMatchObject({
      status: 429,
      retryAfter: undefined,
    });
    const other = createClient({
      getToken: () => 't',
      fetch: respond(403, body, { 'Retry-After': '42' }),
    });
    expect(await other.call('search', { query: 'x' }).catch((e: unknown) => e)).toMatchObject({
      status: 403,
      retryAfter: undefined,
    });
  });

  it('keeps the constructor as it was for every other caller', () => {
    const error = new ApiError(500, 'internal', 'boom');
    expect(error.retryAfter).toBeUndefined();
    expect(new ApiError(429, 'refused', 'wait', undefined, undefined, 3).retryAfter).toBe(3);
  });
});

it('never takes an answer for a call that got none, whatever code its body has', async () => {
  const fetch = respond(502, { error: { code: 'network', message: 'Upstream unavailable' } });
  const client = createClient({ getToken: () => null, fetch });
  await expect(client.session()).rejects.toMatchObject({
    status: 502,
    code: 'internal',
    message: 'The server answered 502.',
  });
});

describe('a server that cannot read its config', () => {
  const REFUSAL = "internal: the server's config cannot be read";
  const why = (status: number, message: string) =>
    new ApiError(status, 'internal', message).configProblem;

  it('is told from a busy one, with the reason when the server gave it', () => {
    expect(why(503, REFUSAL)).toBe('');
    expect(why(503, `${REFUSAL}: exograph.toml: line 3: no: such: key`)).toBe(
      'exograph.toml: line 3: no: such: key',
    );
    expect(why(503, 'internal: the server is busy')).toBeUndefined();
    expect(why(503, `${REFUSAL}y`)).toBeUndefined();
    expect(why(500, REFUSAL)).toBeUndefined();
  });
});

describe('the revision cases adapter (cases-v1)', () => {
  const event = 'a'.repeat(64);
  const candidate = 'b'.repeat(64);
  const evidence = 'c'.repeat(64);
  const requestId = 'd'.repeat(32);

  it('lists cases, reads a case page, reads review history, and submits a verdict without a write session', async () => {
    const fetch = respond(200, { ok: true });
    const client = createClient({ getToken: () => 'exgui_tok', fetch });
    expect(client.cases).toBeDefined();

    await client.cases?.listCases({ cursor: 'cur1', limit: 25 });
    await client.cases?.readCase(event, { cursor: 'cur2', limit: 10 });
    await client.cases?.readReviews(event);
    await client.cases?.submitReview({
      event,
      candidate,
      verdict: 'revise',
      evidence,
      request_id: requestId,
    });

    expect(fetch.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
      ['/api/cases?cursor=cur1&limit=25', 'GET'],
      [`/api/cases?event=${event}&cursor=cur2&limit=10`, 'GET'],
      [`/api/cases/reviews?event=${event}`, 'GET'],
      ['/api/cases/review', 'POST'],
    ]);
    for (const [, init] of fetch.mock.calls) {
      const headers = new Headers(init?.headers);
      expect(headers.get('Authorization')).toBe('Bearer exgui_tok');
      expect(headers.has(SESSION_HEADER)).toBe(false);
      expect(init?.credentials).toBe('omit');
      expect(init?.cache).toBe('no-store');
    }
    const postInit = fetch.mock.calls[3]?.[1];
    expect(new Headers(postInit?.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(typeof postInit?.body === 'string' ? postInit.body : '')).toEqual({
      event,
      candidate,
      verdict: 'revise',
      evidence,
      request_id: requestId,
    });
  });

  it('preserves cases-v1 error codes, Retry-After and 401 notifications', async () => {
    for (const [status, code] of [
      [409, 'review_conflict'],
      [410, 'case_expired'],
      [410, 'cursor_expired'],
      [503, 'case_unavailable'],
      [404, 'not_found'],
    ] as const) {
      const client = createClient({
        getToken: () => 't',
        fetch: respond(
          status,
          { error: { code, message: `failed: ${code}` } },
          status === 503 ? { 'Retry-After': '12' } : {},
        ),
      });
      await expect(client.cases?.readReviews(event)).rejects.toMatchObject({
        status,
        code,
        message: `failed: ${code}`,
        ...(status === 503 ? { retryAfter: 12 } : {}),
      });
    }

    const onUnauthorized = vi.fn();
    const denied = createClient({
      getToken: () => 'revoked_tok',
      onUnauthorized,
      fetch: respond(401, { error: { code: 'refused', message: 'unauthorized' } }),
    });
    await expect(denied.cases?.listCases()).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledWith('revoked_tok');
    await expect(
      denied.cases?.submitReview({
        event,
        candidate,
        evidence,
        verdict: 'retain',
        request_id: requestId,
      }),
    ).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenLastCalledWith('revoked_tok', 'review');
  });

  it('validates handles, request IDs, checksums, verdicts and canonical chains', () => {
    expect(isCaseHandle(event)).toBe(true);
    expect(isCaseHandle('A'.repeat(64))).toBe(false);
    expect(isCaseHandle('a'.repeat(63))).toBe(false);

    expect(isReviewRequestId(requestId)).toBe(true);
    expect(isReviewRequestId('d'.repeat(31))).toBe(false);
    expect(isReviewRequestId(newReviewRequestId())).toBe(true);

    expect(isCaseChecksum(`sha256:${'0'.repeat(64)}`)).toBe(true);
    expect(isCaseChecksum('sha256:short')).toBe(false);

    expect(isCaseVerdict('revise')).toBe(true);
    expect(isCaseVerdict('retain')).toBe(true);
    expect(isCaseVerdict('uncertain')).toBe(true);
    expect(isCaseVerdict('skip')).toBe(false);

    expect(canonicalReviewerChain(['person:bea'])).toBe('person:bea');
    expect(canonicalReviewerChain(['person:bea', 'agent:helper'])).toBe(
      'person:bea > agent:helper',
    );
  });
});
