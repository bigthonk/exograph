// Live note hits for the command palette: search, scope notes, limit 8, detailed,
// 120 ms debounce (design spec section 5). After a 429 or 503 with Retry-After, no
// search is sent until the wait is over (spec 9), even if the palette is closed and
// opened again; then a query typed since is sent, and the refused one waits for Retry.

import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';
import type { Hit } from '../api/generated';
import { useApi } from '../app/session-context';
import { filterHits } from '../search/filters';
import { paletteSearchArgs, parseTypedQuery } from '../search/grammar';

export const PALETTE_DEBOUNCE_MS = 120;

export interface PaletteHits {
  hits: Hit[];
  error: ApiError | undefined;
  loading: boolean;
  /** Seconds the server asked to wait, while live search is paused for it; else 0. */
  wait: number;
  /** The whole wait the server asked for with `error`, when it asked. */
  total: number | undefined;
  /** Sends the query again (the error row). */
  retry: () => void;
  /** The server's wait for the query shown is over: it may be searched again. */
  resumed: boolean;
}

interface Settled {
  key: string;
  /** The retry generation it was sent in. */
  generation: number;
  hits: Hit[];
  error: ApiError | undefined;
  /** The whole wait the server asked for, when `error` carries only what is left of it. */
  asked?: number;
}

/**
 * The server's last wait, kept outside the dialog: closing and reopening the palette
 * does not end it (spec 9).
 */
let paused: { until: number; error: ApiError } | undefined;

/** For tests: forget any wait the server asked for. */
export function resetPalettePause(): void {
  paused = undefined;
}

/** The refusal still in force, with the seconds left as its wait; else null. */
function pauseInForce(): Settled | null {
  if (!paused) return null;
  const left = Math.ceil((paused.until - Date.now()) / 1000);
  if (left <= 0) return null;
  const { status, code, message, body, field } = paused.error;
  return {
    key: '',
    generation: 0,
    hits: [],
    error: new ApiError(status, code, message, body, field, left),
    ...(paused.error.retryAfter === undefined ? {} : { asked: paused.error.retryAfter }),
  };
}

/** A 429 or 503 that came with Retry-After. */
function asksToWait(error: ApiError | undefined): boolean {
  return (
    error !== undefined &&
    (error.status === 429 || error.status === 503) &&
    (error.retryAfter ?? 0) > 0
  );
}

export function usePaletteHits(query: string, enabled: boolean): PaletteHits {
  const api = useApi();
  const parsed = enabled ? parseTypedQuery(query) : null;
  const args = enabled ? paletteSearchArgs(query) : null;
  const key = args === null || parsed === null ? null : JSON.stringify({ args, parsed });
  const [settled, setSettled] = useState<Settled | null>(pauseInForce);
  const [generation, setGeneration] = useState(0);
  const { total, wait } = useRetryAfter(settled?.error);
  const holding = wait > 0;
  const retry = useCallback(() => {
    setGeneration((g) => g + 1);
  }, []);
  // A query refused with a wait in this generation is not sent again on its own, even
  // once the wait is over: that is the person's to ask for (Retry). A query typed since
  // is sent, and any query that failed otherwise is sent again when it comes back.
  const refused =
    settled !== null &&
    settled.key === key &&
    settled.generation === generation &&
    asksToWait(settled.error);
  const send = key !== null && !holding && !refused;

  useEffect(() => {
    if (!send) return;
    const request = JSON.parse(key) as {
      args: NonNullable<ReturnType<typeof paletteSearchArgs>>;
      parsed: ReturnType<typeof parseTypedQuery>;
    };
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      // Sent again (Retry): the last answer for it is no longer shown.
      setSettled((s) => (s?.key === key ? null : s));
      api.call('search', request.args, { signal: controller.signal }).then(
        (answer) => {
          if (controller.signal.aborted) return;
          paused = undefined;
          setSettled({
            key,
            generation,
            hits: filterHits(answer.hits ?? [], request.parsed),
            error: undefined,
          });
        },
        (cause: unknown) => {
          if (controller.signal.aborted) return;
          if (cause instanceof DOMException && cause.name === 'AbortError') return;
          const error =
            cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
          if (asksToWait(error) && error.retryAfter) {
            paused = { until: Date.now() + error.retryAfter * 1000, error };
          }
          setSettled({ key, generation, hits: [], error });
        },
      );
    }, PALETTE_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, key, generation, send]);

  const idle = { wait: 0, total: undefined, retry, resumed: false };
  if (key === null) return { hits: [], error: undefined, loading: false, ...idle };
  // While the server's wait runs, its refusal stands for whatever is typed.
  if (holding && settled) {
    return {
      hits: [],
      error: settled.error,
      loading: false,
      wait,
      total: settled.asked ?? total,
      retry,
      resumed: false,
    };
  }
  if (settled?.key !== key) {
    // A new query must not keep the previous query's hits under the caret.
    return { hits: [], error: undefined, loading: true, ...idle };
  }
  return { hits: settled.hits, error: settled.error, loading: false, ...idle, resumed: refused };
}
