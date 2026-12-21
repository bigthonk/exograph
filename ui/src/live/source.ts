// Chooses the live source. Tests pass a source of their own. The signed-in app loads
// GET /api/trace, then continues with GET /api/events?from=<newest>. Until those routes
// are in the contract, the drawer stays empty rather than inventing calls.

import { ROUTES } from '../api/generated';
import { createEventStream } from './stream';
import { fetchTracePage } from './trace';
import type { LiveSource, StreamHandlers } from './types';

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
  own?: boolean;
  fetch?: typeof globalThis.fetch;
  getToken?: () => string | null;
}

/**
 * History from GET /api/trace (newest first on the wire, shown oldest first), then the
 * SSE stream from the page's newest cursor so nothing is missed or shown twice.
 */
export function createLiveSource(options: LiveSourceOptions = {}): LiveSource {
  const own = options.own ?? false;
  return {
    start(handlers, signal) {
      void (async () => {
        const traceOptions: Parameters<typeof fetchTracePage>[0] = { own, signal };
        if (options.fetch) traceOptions.fetch = options.fetch;
        if (options.getToken) traceOptions.getToken = options.getToken;
        const result = await fetchTracePage(traceOptions);
        if (signal.aborted) return;
        if (result.kind === 'denied') {
          handlers.onDenied('unauthorized');
          return;
        }
        if (result.kind === 'missing') {
          handlers.onOpen();
          return;
        }
        if (result.kind === 'lost') {
          handlers.onLost();
          return;
        }
        if (result.page.reset) handlers.onReset();
        const chronological = [...result.page.events].reverse();
        for (const event of chronological) handlers.onEvent(event);
        handlers.onOpen();
        const from = result.page.newest;
        const streamOptions: Parameters<typeof createEventStream>[0] = {
          own,
          fromOldest: from === undefined,
        };
        if (from !== undefined) streamOptions.from = from;
        if (options.fetch) streamOptions.fetch = options.fetch;
        if (options.getToken) streamOptions.getToken = options.getToken;
        createEventStream(streamOptions).start(handlers, signal);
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
  return createLiveSource({ own });
}
