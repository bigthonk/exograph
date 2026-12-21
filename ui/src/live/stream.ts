// GET /api/events as a fetch stream (design spec 8.6 and 14). EventSource cannot send
// Authorization, so the page reads the body itself. A drop retries with backoff of
// 1s, 2s, 4s, up to 15s, and Last-Event-ID resumes from the last cursor.

import { readToken } from '../api/token';
import { createSseParser, deniedMessage, parseLiveEvent } from './parse';
import type { LiveSource, StreamHandlers } from './types';

const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000] as const;

export interface StreamOptions {
  getToken?: () => string | null;
  fetch?: typeof globalThis.fetch;
  /** First connection asks for every event still kept, then live. */
  fromOldest?: boolean;
  /**
   * First connection continues after this cursor (`GET /api/events?from=<newest>`).
   * Last-Event-ID still wins on a reconnect.
   */
  from?: string;
  /** Include the viewer's own UI calls (`via: ui`). */
  own?: boolean;
  baseUrl?: string;
}

function backoff(attempt: number): number {
  return BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)] ?? 15000;
}

async function refusalMessage(response: Response): Promise<string> {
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
      return body.error.message;
    }
  } catch {
    // The status is enough; the drawer falls back to the lost-stream sentence.
  }
  return 'Live connection lost';
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

async function readStream(
  response: Response,
  handlers: StreamHandlers,
  lastId: { current: string | null },
  signal: AbortSignal,
  token: string | null,
): Promise<'ended' | 'denied'> {
  const body = response.body;
  if (!body) {
    handlers.onLost();
    return 'ended';
  }
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = createSseParser();
  handlers.onOpen();
  try {
    for (;;) {
      if (signal.aborted) return 'ended';
      const { done, value } = await reader.read();
      if (done) break;
      const frames = parser.push(decoder.decode(value, { stream: true }));
      for (const frame of frames) {
        if (frame.id) lastId.current = frame.id;
        if (frame.event === 'call') {
          const event = parseLiveEvent(frame.data, frame.id);
          if (event) handlers.onEvent(event);
        } else if (frame.event === 'reset') {
          handlers.onReset();
        } else if (frame.event === 'gap') {
          handlers.onGap();
        } else if (frame.event === 'denied') {
          handlers.onDenied(deniedMessage(frame.data), token);
          return 'denied';
        } else if (frame.event === 'error') {
          handlers.onLost();
          return 'ended';
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
  return 'ended';
}

export function createEventStream(options: StreamOptions = {}): LiveSource {
  const getToken = options.getToken ?? readToken;
  const fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
  const fromOldest = options.fromOldest ?? options.from === undefined;
  const baseUrl = options.baseUrl ?? '';

  return {
    start(handlers, signal) {
      const lastId = { current: null as string | null };
      let attempt = 0;

      const run = async () => {
        while (!signal.aborted) {
          const token = getToken();
          const headers: Record<string, string> = { Accept: 'text/event-stream' };
          if (token) headers['Authorization'] = `Bearer ${token}`;
          if (lastId.current) headers['Last-Event-ID'] = lastId.current;
          const params = new URLSearchParams();
          if (!lastId.current) {
            if (options.from) params.set('from', options.from);
            else if (fromOldest) params.set('from', 'oldest');
          }
          if (options.own) params.set('own', '1');
          const query = params.toString();
          const url = `${baseUrl}/api/events${query ? `?${query}` : ''}`;
          let response: Response;
          try {
            // EventSource cannot set Authorization; DESIGN 8.6 requires fetch.
            response = await fetchImpl(url, {
              method: 'GET',
              headers,
              credentials: 'omit',
              cache: 'no-store',
              signal,
            });
          } catch (cause) {
            if (cause instanceof DOMException && cause.name === 'AbortError') return;
            handlers.onLost();
            try {
              await sleep(backoff(attempt), signal);
            } catch {
              return;
            }
            attempt += 1;
            continue;
          }
          if (response.status === 401) {
            handlers.onDenied('unauthorized', token);
            return;
          }
          if (response.status === 403) {
            handlers.onLost(await refusalMessage(response));
            return;
          }
          if (!response.ok) {
            handlers.onLost();
            try {
              await sleep(backoff(attempt), signal);
            } catch {
              return;
            }
            attempt += 1;
            continue;
          }
          const before = lastId.current;
          let result: 'ended' | 'denied';
          try {
            result = await readStream(response, handlers, lastId, signal, token);
          } catch (cause) {
            if (cause instanceof DOMException && cause.name === 'AbortError') return;
            handlers.onLost();
            try {
              await sleep(backoff(attempt), signal);
            } catch {
              return;
            }
            attempt += 1;
            continue;
          }
          if (result === 'denied') return;
          if (lastId.current !== before) attempt = 0;
          handlers.onLost();
          try {
            await sleep(backoff(attempt), signal);
          } catch {
            return;
          }
          attempt += 1;
        }
      };

      void run();
    },
  };
}
