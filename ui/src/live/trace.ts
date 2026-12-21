// GET /api/trace: the newest calls the caller may see, a page at a time. The drawer
// loads this page, then continues with GET /api/events?from=<newest>.

import { ApiError, createClient, type ClientOptions } from '../api/client';
import type { TraceQuery } from '../api/generated';
import { readToken } from '../api/token';
import { parseLiveEvent } from './parse';
import type { LiveEvent } from './types';

export interface TracePage {
  events: LiveEvent[];
  older?: string;
  newest?: string;
  reset?: boolean;
}

export interface TraceOptions {
  getToken?: () => string | null;
  fetch?: typeof globalThis.fetch;
  own?: boolean;
  limit?: number;
  before?: string;
  baseUrl?: string;
  signal?: AbortSignal;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Reads a TracePage body. Events that fail the schema are dropped. */
export function parseTracePage(body: unknown): TracePage | null {
  if (!isRecord(body) || !Array.isArray(body['events'])) return null;
  const events: LiveEvent[] = [];
  for (const item of body['events']) {
    const event = parseLiveEvent(JSON.stringify(item));
    if (event) events.push(event);
  }
  const page: TracePage = { events };
  if (typeof body['older'] === 'string') page.older = body['older'];
  if (typeof body['newest'] === 'string') page.newest = body['newest'];
  if (body['reset'] === true) page.reset = true;
  return page;
}

export type TraceResult =
  | { kind: 'page'; page: TracePage }
  | { kind: 'missing' }
  | { kind: 'denied'; token: string | null }
  | { kind: 'refused'; message: string }
  | { kind: 'lost'; message?: string };

/** Loads one page of GET /api/trace through the typed client. */
export async function fetchTracePage(options: TraceOptions = {}): Promise<TraceResult> {
  const getToken = options.getToken ?? readToken;
  const token = getToken();
  const clientOptions: ClientOptions = {
    getToken,
    baseUrl: options.baseUrl ?? '',
  };
  if (options.fetch) clientOptions.fetch = options.fetch;
  const client = createClient(clientOptions);
  const query: TraceQuery = { limit: options.limit ?? 100 };
  if (options.own) query.own = '1';
  if (options.before) query.before = options.before;
  try {
    const body = options.signal
      ? await client.get('trace', query, { signal: options.signal })
      : await client.get('trace', query);
    const page = parseTracePage(body);
    if (!page) return { kind: 'lost' };
    return { kind: 'page', page };
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    // A body cut off mid-read is not an ApiError; it is a dropped connection, and the
    // drawer retries it with backoff like any other (spec 8.6).
    if (!(cause instanceof ApiError)) return { kind: 'lost' };
    if (cause.status === 404) return { kind: 'missing' };
    if (cause.status === 401) return { kind: 'denied', token };
    // The server's own sentence when it sent one; otherwise the same words as a
    // refused GET /api/events.
    if (cause.status === 403) {
      return { kind: 'refused', message: cause.body ? cause.message : 'Live connection lost' };
    }
    return { kind: 'lost' };
  }
}
