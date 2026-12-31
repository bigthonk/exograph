// The one way the UI talks to the server: a typed client over docs/contract/api-v1.json.
//
// Every tool is POST /api/<tool> with its arguments as JSON, answered with the tool's
// result, or with the error body of contract 3.3 and the HTTP status of its code. A read
// route of the views (GET /api/graph, GET /api/review) takes its query in the query
// string and answers the same way. The caller is whoever the token names; nothing the UI
// sends can change that.
//
// A composer or the review inbox works in a write session of its own (design spec 8.4):
// openSession() opens one, every call made with { session } runs in it (the
// Exograph-Session header), so its write records what that session read and not what
// the tab browsed, and the write ends it. closeSession() ends it when the person
// cancels.

import {
  CASES_ROUTES,
  type CaseDetailPage,
  type CaseListPage,
  type CaseReview,
  type CaseReviewHistory,
  type CasesClient,
  type CasesErrorCode,
} from './cases';
import {
  ROUTES,
  type ErrorBody,
  type ErrorCode,
  type GetQuery,
  type GetResult,
  type GetRouteName,
  type PostRequest,
  type PostResult,
  type PostRouteName,
  type Session,
  type ToolArgs,
  type ToolName,
  type ToolResult,
  type WriteSession,
} from './generated';

/** The header that names the write session a call runs in. */
export const SESSION_HEADER = 'Exograph-Session';
const ROOT_HEADER = 'Exograph-Root-Id';

// How a server words that refusal. Its status and code are those of a busy server too.
const CONFIG_REFUSAL = /^(?:internal: )?the server's config cannot be read(?:: (.*))?$/s;

/** A failed call: the server's error code and message, or a transport failure. */
export class ApiError extends Error {
  override readonly name = 'ApiError';
  /** The HTTP status; 0 when the server could not be reached. */
  readonly status: number;
  /** The code of contract 3.3 (or cases-v1), or `network` when no answer came. */
  readonly code: ErrorCode | CasesErrorCode | 'network';
  /** For `invalid_argument`: the argument refused. */
  readonly field: string | undefined;
  /** The whole error body, when the server sent one. */
  readonly body: ErrorBody | undefined;
  /**
   * For a `429` or a `503`: how many seconds the server asked to wait before trying
   * again (its `Retry-After`), when it said.
   */
  readonly retryAfter: number | undefined;

  constructor(
    status: number,
    code: ErrorCode | CasesErrorCode | 'network',
    message: string,
    body?: ErrorBody,
    field?: string,
    retryAfter?: number,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.body = body;
    this.field = field;
    this.retryAfter = retryAfter;
  }

  /**
   * Set when the server runs but refuses every call because it cannot read its
   * `exograph.toml`: the reason, with the line of the file when it has one, or '' when
   * the server keeps the reason to its log, as a hosted one does.
   */
  get configProblem(): string | undefined {
    const refusal = this.status === 503 ? CONFIG_REFUSAL.exec(this.message) : null;
    return refusal ? (refusal[1] ?? '') : undefined;
  }

  /** The token is missing, wrong, expired or revoked: sign in again. */
  get unauthorized(): boolean {
    return this.status === 401;
  }
}

/** A recovered dialog belongs to one authenticated session until it closes. */
export interface SessionBinding {
  token: string;
  signal: AbortSignal;
  /** Optional signal for non-draft write-session cleanup (DELETE /api/session/<id>). */
  cleanupSignal?: AbortSignal;
  accept: (session: SessionInfo) => boolean;
}

export interface ClientOptions {
  binding?: SessionBinding;
  /** Where the server is; '' for the origin the page came from. */
  baseUrl?: string;
  /** The bearer token of this tab, read for every call. */
  getToken: () => string | null;
  /**
   * Called when the server answers 401, with the token the refused call carried (null
   * when it carried none), so the UI can ask to sign in again unless the tab has a newer
   * token by now.
   */
  onUnauthorized?: (token: string | null, refusedWrite?: 'review') => void;
  /** For tests. */
  fetch?: typeof globalThis.fetch;
}

export interface CallOptions {
  signal?: AbortSignal;
  /**
   * A write session from openSession(): the call runs in it. Tool calls and review
   * triage posts use it; a session that has ended, or is another credential's, is a
   * 404 not_found ApiError.
   */
  session?: string;
  /** Final synchronous gate checked immediately before fetch (after any session check). */
  canSend?: () => boolean;
}

/** The options of a call that runs in no write session. */
export type PlainCallOptions = Omit<CallOptions, 'session' | 'canSend'>;

/** The optional identity is transport metadata, outside the API v1 JSON. */
export type SessionInfo = Session & { rootId?: string | null };

export interface ApiClient {
  /** True on a client bound to one recovered dialog session (checks /api/session per call). */
  readonly isBound?: boolean;
  /** A separate client for the lifetime of one recovered dialog. */
  bindSession?(binding: SessionBinding): ApiClient;
  /** GET /api/session: who the caller is and what it reaches. */
  session(options?: PlainCallOptions): Promise<SessionInfo>;
  /**
   * POST /api/session/new: a write session for one composer, its id to pass as
   * CallOptions.session. It ends when a note_append in it succeeds, on closeSession(), or
   * after five minutes without a call; a refused write leaves it open.
   */
  openSession(options?: PlainCallOptions): Promise<string>;
  /**
   * DELETE /api/session/<id>: ends a write session. One that has ended already (its
   * write succeeded, or it sat idle) resolves too: either way it is gone.
   */
  closeSession(id: string, options?: PlainCallOptions): Promise<void>;
  /** POST /api/<tool>. */
  call<K extends ToolName>(
    tool: K,
    args: ToolArgs[K],
    options?: CallOptions,
  ): Promise<ToolResult[K]>;
  /** GET /api/<route>?<query>: a read route of the views. */
  get<K extends GetRouteName>(
    route: K,
    query?: GetQuery[K],
    options?: PlainCallOptions,
  ): Promise<GetResult[K]>;
  /** POST /api/review/draft, /accept, /correct or /dismiss. */
  post<K extends PostRouteName>(
    route: K,
    body: PostRequest[K],
    options?: CallOptions,
  ): Promise<PostResult[K]>;
  /** Narrow adapter for the additive revision-cases and review verdict routes (cases-v1). */
  readonly cases?: CasesClient;
}

/**
 * A query as its query string: each parameter that has a value, percent-encoded, in the
 * order given; '' when none has. The server refuses an empty or repeated parameter, so
 * neither is sent.
 */
export function queryString(query: object | undefined): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null || value === '') continue;
    if (typeof value !== 'string' && typeof value !== 'number' && typeof value !== 'boolean') {
      throw new TypeError(`query parameter ${name} is not a string or a number`);
    }
    params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : '';
}

// The three forms of an HTTP-date (RFC 9110 5.6.7), each in GMT, with named groups.
const IMF_DATE =
  /^[A-Z][a-z]{2}, (?<day>\d{2}) (?<month>[A-Z][a-z]{2}) (?<year>\d{4}) (?<time>\d{2}:\d{2}:\d{2}) GMT$/;
const RFC850_DATE =
  /^[A-Z][a-z]+, (?<day>\d{2})-(?<month>[A-Z][a-z]{2})-(?<year>\d{2}) (?<time>\d{2}:\d{2}:\d{2}) GMT$/;
const ASCTIME_DATE =
  /^[A-Z][a-z]{2} (?<month>[A-Z][a-z]{2}) (?<day>[ \d]\d) (?<time>\d{2}:\d{2}:\d{2}) (?<year>\d{4})$/;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** An HTTP-date as milliseconds since the epoch; undefined when it is not one. */
function httpDate(value: string, now: number): number | undefined {
  const match = IMF_DATE.exec(value) ?? RFC850_DATE.exec(value) ?? ASCTIME_DATE.exec(value);
  const groups = match?.groups;
  if (!groups) return undefined;
  const month = MONTHS.indexOf(groups['month'] ?? '');
  const day = Number(groups['day']);
  const [hour = NaN, minute = NaN, second = NaN] = (groups['time'] ?? '').split(':').map(Number);
  let year = Number(groups['year']);
  if ((groups['year'] ?? '').length === 2) {
    // RFC 9110: a two-digit year more than 50 years ahead is the latest past one.
    const thisYear = new Date(now).getUTCFullYear();
    year += thisYear - (thisYear % 100);
    if (year > thisYear + 50) year -= 100;
  }
  if (month < 0 || day < 1 || day > 31 || hour > 23 || minute > 59 || second > 60) {
    return undefined;
  }
  const at = Date.UTC(year, month, day, hour, minute, second);
  // A day the month does not have (31 Feb) rolls over: not a date.
  return new Date(at).getUTCDate() === day ? at : undefined;
}

/** The longest wait taken from `Retry-After`: a day. Longer asks are read as a day. */
export const MAX_RETRY_AFTER = 86_400;

/**
 * A `Retry-After` header as whole seconds from `now`: delta-seconds as given, an
 * HTTP-date as the seconds until then (rounded up, 0 once it has passed), at most
 * MAX_RETRY_AFTER. Anything else, or no header, is undefined.
 */
export function parseRetryAfter(
  header: string | null | undefined,
  now: number = Date.now(),
): number | undefined {
  const value = header?.trim();
  if (!value) return undefined;
  if (/^\d+$/.test(value)) {
    // Any run of digits is a wait; one too long for a number is the longest (RFC 9111 1.2.2).
    return Math.min(Number(value), MAX_RETRY_AFTER);
  }
  const at = httpDate(value, now);
  if (at === undefined) return undefined;
  return Math.min(MAX_RETRY_AFTER, Math.max(0, Math.ceil((at - now) / 1000)));
}

/**
 * An error body of contract 3.3. `network` is this client's own code, for a call that got
 * no answer: a body that has it (a proxy's, say) is not one.
 */
function isErrorBody(value: unknown): value is ErrorBody {
  if (typeof value !== 'object' || value === null || !('error' in value)) return false;
  const { error } = value;
  return (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof error.code === 'string' &&
    error.code !== 'network' &&
    'message' in error &&
    typeof error.message === 'string'
  );
}

export function createClient(options: ClientOptions): ApiClient {
  const baseUrl = options.baseUrl ?? '';
  const binding = options.binding;
  const refused = () => new ApiError(503, 'refused', 'Could not verify access to this memory.');
  const fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);

  async function request(
    method: 'GET' | 'POST' | 'DELETE',
    path: string,
    body: unknown,
    call?: CallOptions,
    cleanup = false,
  ): Promise<unknown> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    const token = binding ? binding.token : options.getToken();
    const bindingSignal = binding
      ? cleanup
        ? (binding.cleanupSignal ?? binding.signal)
        : binding.signal
      : undefined;
    const signal = bindingSignal
      ? call?.signal
        ? AbortSignal.any([bindingSignal, call.signal])
        : bindingSignal
      : call?.signal;
    const current = () => !binding || (!!token && !signal?.aborted && token === options.getToken());
    // The session request is itself the check. Every other route waits for
    // its own check, including subsequent pages and write-session operations.
    if (binding && path !== ROUTES.session) {
      try {
        await request('GET', ROUTES.session, undefined, plain(call), cleanup);
      } catch {
        throw refused();
      }
    }
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (method === 'POST') headers['Content-Type'] = 'application/json';
    if (path === ROUTES.session) headers[ROOT_HEADER] = 'request';
    if (call?.session) headers[SESSION_HEADER] = call.session;
    // No asynchronous work between this last comparison and fetch. Always
    // send the original token, even if session storage changes.
    if (!current()) throw refused();
    if (call?.canSend && !call.canSend()) throw refused();
    let response: Response;
    try {
      response = await fetchImpl(baseUrl + path, {
        method,
        headers,
        ...(method === 'POST' ? { body: JSON.stringify(body) } : {}),
        credentials: 'omit',
        cache: 'no-store',
        ...(signal ? { signal } : {}),
      });
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
      throw new ApiError(0, 'network', 'The Exograph server could not be reached.');
    }
    let parsed: unknown = undefined;
    const text = await response.text();
    // A fetch (or its body) can settle after cancellation. No stale callback
    // may refresh the page or sign out a later session, even with the same token.
    if (!current()) throw refused();
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = undefined;
      }
    }
    if (response.ok) {
      // Every answer of the API is a JSON object; anything else is not an answer.
      if (typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)) {
        if (path === ROUTES.session) {
          const id = response.headers.get(ROOT_HEADER);
          const session = {
            ...parsed,
            rootId: id && /^[0-9a-f]{32}$/.test(id) ? id : null,
          } as SessionInfo;
          if (binding && !binding.accept(session)) throw refused();
          return session;
        }
        return parsed;
      }
      throw new ApiError(response.status, 'internal', 'The server answered without JSON.');
    }
    if (response.status === 401) {
      if (path === CASES_ROUTES.review) options.onUnauthorized?.(token, 'review');
      else options.onUnauthorized?.(token);
    }
    // Only a 429 or a 503 asks the caller to wait (contract 7.4, 7.5).
    const retryAfter =
      response.status === 429 || response.status === 503
        ? parseRetryAfter(response.headers.get('Retry-After'))
        : undefined;
    if (isErrorBody(parsed)) {
      throw new ApiError(
        response.status,
        parsed.error.code,
        parsed.error.message,
        parsed,
        parsed.error.field,
        retryAfter,
      );
    }
    throw new ApiError(
      response.status,
      response.status >= 500 ? 'internal' : 'refused',
      `The server answered ${response.status}.`,
      undefined,
      undefined,
      retryAfter,
    );
  }

  // Tool calls and review triage posts run in a write session; the other routes are
  // sent without one.
  const plain = (call?: CallOptions): PlainCallOptions | undefined =>
    call?.signal ? { signal: call.signal } : undefined;

  return {
    ...(binding
      ? { isBound: true }
      : {
          bindSession: (bound: SessionBinding) => createClient({ ...options, binding: bound }),
        }),
    session: async (call) =>
      (await request('GET', ROUTES.session, undefined, plain(call))) as SessionInfo,
    openSession: async (call) => {
      const opened = (await request('POST', ROUTES.session_new, {}, plain(call))) as WriteSession;
      if (typeof opened.session !== 'string' || opened.session === '') {
        throw new ApiError(200, 'internal', 'The server opened no write session.');
      }
      return opened.session;
    },
    closeSession: async (id, call) => {
      const path = ROUTES.session_close.replace('{id}', encodeURIComponent(id));
      try {
        await request('DELETE', path, undefined, plain(call), true);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404 && error.code === 'not_found') return;
        throw error;
      }
    },
    call: async (tool, args, call) =>
      (await request('POST', ROUTES[tool], args, call)) as ToolResult[typeof tool],
    get: async (route, query, call) =>
      (await request(
        'GET',
        ROUTES[route] + queryString(query),
        undefined,
        plain(call),
      )) as GetResult[typeof route],
    post: async (route, body, call) =>
      (await request('POST', ROUTES[route], body, call)) as PostResult[typeof route],
    cases: {
      listCases: async (query, call) =>
        (await request(
          'GET',
          CASES_ROUTES.cases + queryString(query),
          undefined,
          plain(call),
        )) as CaseListPage,
      readCase: async (event, query, call) =>
        (await request(
          'GET',
          CASES_ROUTES.cases + queryString({ event, cursor: query?.cursor, limit: query?.limit }),
          undefined,
          plain(call),
        )) as CaseDetailPage,
      readReviews: async (event, call) =>
        (await request(
          'GET',
          CASES_ROUTES.reviews + queryString({ event }),
          undefined,
          plain(call),
        )) as CaseReviewHistory,
      submitReview: async (body, call) =>
        (await request('POST', CASES_ROUTES.review, body, plain(call))) as CaseReview,
    },
  };
}
