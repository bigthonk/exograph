// How long a view waits before it offers Try again (design spec 9): a `429` enables
// Retry after the server's `Retry-After` delay, and a `503` that gives one is treated the
// same. Shared by the views that show a retryable error (inspector, atlas, search).

import { useEffect, useState } from 'react';

import { ApiError } from './client';

export interface RetryAfter {
  /** Seconds the server asked to wait for this error; undefined when it did not ask. */
  total: number | undefined;
  /** Seconds still to wait: counts down once a second to 0, when Retry may be offered. */
  wait: number;
}

/**
 * The wait the server asked for with `error` (a `429` or `503` with `Retry-After`),
 * counting down once a second. A new error starts its own count; any other error, or
 * none, waits 0.
 */
export function useRetryAfter(error: unknown): RetryAfter {
  const total =
    error instanceof ApiError && (error.status === 429 || error.status === 503)
      ? error.retryAfter
      : undefined;
  const [count, setCount] = useState({ error, wait: total ?? 0 });
  let current = count;
  if (count.error !== error) {
    current = { error, wait: total ?? 0 };
    setCount(current);
  }
  const { wait } = current;
  const counting = wait > 0;
  useEffect(() => {
    if (!counting) return;
    const timer = setInterval(() => {
      setCount((c) => (c.error === error && c.wait > 0 ? { error, wait: c.wait - 1 } : c));
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, [error, counting]);
  return { total, wait };
}
