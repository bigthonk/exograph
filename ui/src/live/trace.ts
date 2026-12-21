// GET /api/trace: the newest calls the caller may see, a page at a time. The drawer
// loads this page, then continues with GET /api/events?from=<newest>.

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

/** Loads one page of GET /api/trace. A 404 means the activity backend is not served yet. */
export async function fetchTracePage(options: TraceOptions = {}): Promise<TraceResult> {
  const getToken = options.getToken ?? readToken;
  const fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
  const params = new URLSearchParams();
  params.set('limit', String(options.limit ?? 100));
  if (options.own) params.set('own', '1');
  if (options.before) params.set('before', options.before);
  const headers: Record<string, string> = { Accept: 'application/json' };
  const token = getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  let response: Response;
  try {
    const init: RequestInit = {
      method: 'GET',
      headers,
      credentials: 'omit',
      cache: 'no-store',
    };
    if (options.signal) init.signal = options.signal;
    response = await fetchImpl(`${options.baseUrl ?? ''}/api/trace?${params.toString()}`, init);
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    return { kind: 'lost' };
  }
  if (response.status === 404) return { kind: 'missing' };
  if (response.status === 401) return { kind: 'denied', token };
  if (response.status === 403) {
    let message = 'Live connection lost';
    try {
      const body = (await response.json()) as unknown;
      if (
        typeof body === 'object' &&
        body !== null &&
        'error' in body &&
        typeof body.error === 'object' &&
        body.error !== null &&
        'message' in body.error &&
        typeof body.error.message === 'string'
      ) {
        message = body.error.message;
      }
    } catch {
      // Keep the fallback sentence; a 403 is still a refusal, not a drop.
    }
    return { kind: 'refused', message };
  }
  if (!response.ok) return { kind: 'lost' };
  let body: unknown;
  try {
    body = (await response.json()) as unknown;
  } catch {
    return { kind: 'lost' };
  }
  const page = parseTracePage(body);
  if (!page) return { kind: 'lost' };
  return { kind: 'page', page };
}
