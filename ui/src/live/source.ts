// Chooses the live source. Tests pass a source of their own. The signed-in app loads
// GET /api/trace through the typed client, then continues with GET /api/events?from=<newest>.
// When no stream is available the tab keeps polling GET /api/trace.
// Until GET /api/trace is in the contract, LiveHost renders nothing.

import { ROUTES } from '../api/generated';
import { createEventStream } from './stream';
import { fetchTracePage } from './trace';
import type { LiveSource, StreamHandlers } from './types';

const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000] as const;

/** What the drawer says when GET /api/trace is not there for this caller (404). */
export const UNAVAILABLE = 'Trace history unavailable';

function backoff(attempt: number): number {
  return BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)] ?? 15000;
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

function emptySource(): LiveSource {
  return {
    start(handlers: StreamHandlers) {
      handlers.onOpen();
    },
  };
}

/** True once gen:api has recorded GET /api/trace from the contract. */
export function liveBackendServed(routes: object = ROUTES): boolean {
  return 'trace' in routes;
}

export interface LiveSourceOptions {
  /** The signed-in frame shares its origin's connections with other tabs. */
  coordinateTabs?: boolean;
  own?: boolean;
  fetch?: typeof globalThis.fetch;
  getToken?: () => string | null;
  baseUrl?: string;
}

/**
 * History from GET /api/trace (newest first on the wire, shown oldest first), then the
 * SSE stream from the page's newest cursor so nothing is missed or shown twice.
 * A failed history page retries with the same backoff as the stream.
 */
export function createLiveSource(options: LiveSourceOptions = {}): LiveSource {
  const own = options.own ?? false;
  return {
    start(handlers, signal) {
      void (async () => {
        let attempt = 0;
        while (!signal.aborted) {
          const traceOptions: Parameters<typeof fetchTracePage>[0] = { own, signal };
          if (options.fetch) traceOptions.fetch = options.fetch;
          if (options.getToken) traceOptions.getToken = options.getToken;
          if (options.baseUrl) traceOptions.baseUrl = options.baseUrl;
          const result = await fetchTracePage(traceOptions);
          signal.throwIfAborted();
          if (result.kind === 'denied') {
            handlers.onDenied('unauthorized', result.token);
            return;
          }
          if (result.kind === 'missing') {
            // No answer is not an empty one: only a page says that there are no calls.
            // Like a refusal it ends this trace, and nothing kept from before stays.
            handlers.onLost(UNAVAILABLE, true);
            return;
          }
          if (result.kind === 'refused') {
            handlers.onLost(result.message, true);
            return;
          }
          if (result.kind === 'lost') {
            handlers.onLost(result.message);
            try {
              await sleep(backoff(attempt), signal);
            } catch {
              return;
            }
            attempt += 1;
            continue;
          }
          if (result.page.reset) handlers.onReset();
          const pages = [result.page];
          let older = result.page.older;
          let pageFailed = false;
          // Ten pages of at most 100, even if a page is empty or the file resets.
          for (let page = 1; older !== undefined && page < 10; page += 1) {
            const moreOptions: Parameters<typeof fetchTracePage>[0] = {
              own,
              before: older,
              limit: 100,
              signal,
            };
            if (options.fetch) moreOptions.fetch = options.fetch;
            if (options.getToken) moreOptions.getToken = options.getToken;
            if (options.baseUrl) moreOptions.baseUrl = options.baseUrl;
            const more = await fetchTracePage(moreOptions);
            signal.throwIfAborted();
            if (more.kind === 'denied') {
              handlers.onDenied('unauthorized', more.token);
              return;
            }
            if (more.kind === 'refused') {
              handlers.onLost(more.message, true);
              return;
            }
            if (more.kind !== 'page') {
              pageFailed = true;
              break;
            }
            if (more.page.reset || !more.page.newest) {
              // The cursor belonged to a previous file. This is a new first page.
              handlers.onReset();
              pages.length = 0;
            }
            pages.push(more.page);
            older = more.page.older;
          }
          const from = pages[0]?.newest;
          handlers.onHistory?.(from?.split('-')[0]);
          const chronological = pages.flatMap((page) => page.events).reverse();
          for (const event of chronological) handlers.onEvent(event);
          if (older !== undefined) handlers.onGap(pageFailed ? undefined : 'limit');
          handlers.onOpen();
          const streamOptions: Parameters<typeof createEventStream>[0] = {
            coordinateTabs: options.coordinateTabs ?? false,
            own,
            fromOldest: from === undefined,
          };
          if (from !== undefined) streamOptions.from = from;
          if (options.fetch) streamOptions.fetch = options.fetch;
          if (options.getToken) streamOptions.getToken = options.getToken;
          if (options.baseUrl) streamOptions.baseUrl = options.baseUrl;
          createEventStream(streamOptions).start(handlers, signal);
          return;
        }
      })().catch((cause: unknown) => {
        if (cause instanceof DOMException && cause.name === 'AbortError') return;
        handlers.onLost();
      });
    },
  };
}

export function resolveLiveSource(injected?: LiveSource, own = false): LiveSource {
  if (injected) return injected;
  if (!liveBackendServed()) return emptySource();
  return createLiveSource({ own, coordinateTabs: true });
}
