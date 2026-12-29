// GET /api/events as a fetch stream (design spec 8.6 and 14). EventSource cannot send
// Authorization, so the page reads the body itself. A drop retries with backoff of
// 1s, 2s, 4s, up to 15s, and Last-Event-ID resumes from the last cursor.
// Visible tabs without a stream read finite GET /api/trace pages instead.

import { readToken } from '../api/token';
import { createSseParser, deniedMessage, parseLiveEvent } from './parse';
import { type Outcome, streamSlot } from './streamSlot';
import { fetchTracePage, type TracePage } from './trace';
import type { LiveSource, StreamHandlers } from './types';

const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000] as const;

export interface StreamOptions {
  coordinateTabs?: boolean;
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

/** The page ends before we can be sure it reaches the last delivered call. */
function mayHaveMissed(previous: string | undefined, older: string | undefined): boolean {
  if (!older) return false;
  const [epoch, seq] = previous?.split('-') ?? [];
  const [pageEpoch, first] = older.split('-');
  return epoch !== pageEpoch || Number(first) > Number(seq) + 1;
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
  historyThrough: string | undefined,
): Promise<'ended' | 'denied'> {
  const body = response.body;
  if (!body) return 'ended';
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = createSseParser();
  const [epoch, seq] = historyThrough?.split('-') ?? [];
  handlers.onOpen();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done || signal.aborted) break;
      const frames = parser.push(decoder.decode(value, { stream: true }));
      for (const frame of frames) {
        if (frame.id) lastId.current = frame.id;
        if (frame.event === 'call') {
          const event = parseLiveEvent(frame.data, frame.id);
          if (event) {
            const history =
              epoch !== undefined && frame.id?.split('-')[0] === epoch && event.seq <= Number(seq);
            handlers.onEvent(event, history);
          }
        } else if (frame.event === 'reset') {
          handlers.onReset();
        } else if (frame.event === 'gap') {
          handlers.onGap();
        } else if (frame.event === 'denied') {
          handlers.onDenied(deniedMessage(frame.data), token);
          return 'denied';
        } else if (frame.event === 'error') {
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
      let history = false;
      let historyThrough: string | undefined;

      const page = async (
        connection: AbortSignal,
        limit: number,
      ): Promise<TracePage | 'retry' | 'stop'> => {
        const result = await fetchTracePage({ ...options, signal: connection, limit });
        connection.throwIfAborted();
        if (result.kind === 'denied') {
          handlers.onDenied('unauthorized', result.token);
          return 'stop';
        }
        if (result.kind === 'refused') {
          handlers.onLost(result.message, true);
          return 'stop';
        }
        return result.kind === 'page' ? result.page : 'retry';
      };

      const listen = async (connection: AbortSignal): Promise<Outcome> => {
        connection.throwIfAborted();
        if (history) {
          // The snapshot only marks which calls are history. Resume from the
          // original cursor so the server can still report pruning and resets.
          const boundary = await page(connection, 1);
          if (typeof boundary === 'string') return boundary;
          historyThrough = boundary.newest;
          history = false;
        }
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
        const before = lastId.current;
        try {
          const response = await fetchImpl(url, {
            method: 'GET',
            headers,
            credentials: 'omit',
            cache: 'no-store',
            signal: connection,
          });
          connection.throwIfAborted();
          if (response.status === 401) {
            handlers.onDenied('unauthorized', token);
            return 'stop';
          }
          if (response.status === 403) {
            handlers.onLost(await refusalMessage(response), true);
            return 'stop';
          }
          if (response.ok) {
            const result = await readStream(
              response,
              handlers,
              lastId,
              connection,
              token,
              historyThrough,
            );
            if (result === 'denied') return 'stop';
          }
        } catch {
          // Network failures and a dropped body both retry below.
        }
        if (lastId.current !== before) attempt = 0;
        return connection.aborted ? 'yield' : 'retry';
      };

      const readPage = async (connection: AbortSignal): Promise<Outcome> => {
        const previous = lastId.current ?? options.from;
        let result = await page(connection, history ? 1000 : 100);
        if (typeof result === 'string') return result;
        // A burst can exceed a normal page. Read up to the drawer's full
        // capacity before advancing the cursor past anything we could show.
        if (!history && mayHaveMissed(previous, result.older)) {
          result = await page(connection, 1000);
          if (typeof result === 'string') return result;
        }
        const { events, newest, older } = result;
        const [epoch, seq] = previous?.split('-') ?? [];
        const pageEpoch = newest?.split('-')[0];
        const reset = previous !== undefined && newest !== undefined && pageEpoch !== epoch;
        if (reset) handlers.onReset();
        const after = reset ? 0 : Number(seq ?? 0);
        if (mayHaveMissed(previous, older)) handlers.onGap();
        handlers.onOpen(true);
        for (const event of events.reverse()) {
          if (event.seq <= after) continue;
          if (pageEpoch) event.cursor = `${pageEpoch}-${event.seq}`;
          handlers.onEvent(event, history);
        }
        if (newest) lastId.current = newest;
        attempt = 0;
        return 'poll';
      };

      const cancelled = () => signal.aborted;
      // A browser may freeze a timer until the page is already visible again.
      const rememberHide = () => {
        history = true;
      };
      const run = async () => {
        while (!cancelled()) {
          const result = options.coordinateTabs
            ? await streamSlot(signal, listen, readPage)
            : await listen(signal);
          if (signal.aborted || result === 'stop') return;
          if (result === 'yield') {
            history = true;
            continue;
          }
          if (result === 'poll') {
            history = false;
          } else {
            handlers.onLost();
          }
          if (options.coordinateTabs) document.addEventListener('visibilitychange', rememberHide);
          try {
            await sleep(backoff(attempt), signal);
          } catch {
            return;
          } finally {
            if (options.coordinateTabs)
              document.removeEventListener('visibilitychange', rememberHide);
          }
          if (result === 'retry') attempt += 1;
        }
      };

      void run();
    },
  };
}
