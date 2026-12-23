// A list the server answers a page at a time (the Review Inbox, Agent Activity): the
// first page for a query, More to follow the cursor, a quiet refresh while a write is
// being indexed, and the `cursor_expired` rule of design spec section 9 (start the
// listing again from the first page, and say so). Owned by the review and activity
// views.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import { quietFailure } from '../live/changes';

/** One page of a listing, as the read routes answer. */
export interface ListPage<T> {
  items: T[];
  more: boolean;
  cursor?: string | undefined;
  /** For a queue: how many items it holds in all. */
  total?: number | undefined;
  /** The server shortened something to the byte cap. */
  cut?: boolean | undefined;
}

/** Fetches one page: from `cursor`, or the first page; `limit` only for a refresh. */
export type FetchPage<Q, T> = (
  query: Q,
  page: { cursor?: string; limit?: number },
  signal: AbortSignal,
) => Promise<ListPage<T>>;

export interface PagedList<T> {
  items: T[];
  total: number | undefined;
  more: boolean;
  cut: boolean;
  /** The first page is on its way (a refresh and More do not count). */
  loading: boolean;
  /** More is on its way. */
  loadingMore: boolean;
  /** Why the latest fetch failed. */
  error: ApiError | undefined;
  /** The listing started over because its cursor expired. */
  restarted: boolean;
  loadMore: () => void;
  /** Fetches the first page again, showing the loading state. */
  reload: () => void;
  /** Fetches again as many items as are shown, keeping them on screen meanwhile. */
  refresh: () => void;
  /**
   * The same for a memory that changed under the page (live/changes.ts): a failure is
   * not shown and changes nothing, and nothing is asked while a failure is shown, which
   * Retry answers, or before the first page.
   */
  refreshQuietly: () => void;
  /** A quiet refresh is on its way. */
  refreshingQuietly: boolean;
  /** Calls that refresh off: its answer is not put in place. */
  cancelQuiet: () => void;
}

interface Ask {
  key: string | null;
  n: number;
  mode: 'first' | 'more' | 'refresh';
  cursor?: string | undefined;
  limit?: number | undefined;
  /** A refresh whose failure is not shown. */
  quiet?: boolean;
}

interface Settled<T> {
  key: string;
  n: number;
  items: T[];
  more: boolean;
  cursor: string | undefined;
  total: number | undefined;
  cut: boolean;
  error: ApiError | undefined;
  restarted: boolean;
}

/** One list for "no items", so a view can tell when its items changed. */
const NO_ITEMS: never[] = [];

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
}

/**
 * Pages through `fetch` for `query`; a null query fetches nothing. `maxLimit` bounds a
 * refresh: it asks for as many items as are shown, up to that, and keeps the rows shown
 * beyond it (`keyOf` tells rows apart, so a row that moved up is not shown twice).
 * `pageSize` is the route's page: a quiet refresh asks for that many at least, so rows
 * that join a short or empty list are all listed, as a reload would list them.
 */
export function usePagedList<Q, T>(
  query: Q | null,
  fetch: FetchPage<Q, T>,
  {
    maxLimit = 200,
    keyOf = (item: T) => JSON.stringify(item),
    pageSize = 1,
  }: { maxLimit?: number; keyOf?: (item: T) => string; pageSize?: number } = {},
): PagedList<T> {
  const keyOfRef = useRef(keyOf);
  useEffect(() => {
    keyOfRef.current = keyOf;
  });
  // The quiet refresh on its way, to call it off.
  const quietCall = useRef<AbortController | null>(null);
  const key = query === null ? null : JSON.stringify(query);
  const [ask, setAsk] = useState<Ask>({ key, n: 0, mode: 'first' });
  if (ask.key !== key) setAsk({ key, n: ask.n + 1, mode: 'first' });
  const [settled, setSettled] = useState<Settled<T> | null>(null);

  useEffect(() => {
    if (ask.key === null || ask.key !== key) return;
    const controller = new AbortController();
    if (ask.quiet) quietCall.current = controller;
    const q = JSON.parse(ask.key) as Q;
    const page: { cursor?: string; limit?: number } = {};
    if (ask.cursor !== undefined) page.cursor = ask.cursor;
    if (ask.limit !== undefined) page.limit = ask.limit;
    const askKey = ask.key;
    fetch(q, page, controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setSettled((prev) => {
          const same = prev?.key === askKey;
          // Only a full head with more after it leaves the old rows after it standing; a
          // shorter answer is the whole listing now.
          if (
            ask.mode === 'refresh' &&
            same &&
            ask.limit !== undefined &&
            result.more &&
            result.items.length >= ask.limit
          ) {
            const keyOf = keyOfRef.current;
            const seen = new Set(result.items.map(keyOf));
            // Where the new head ends in the rows shown. If its last row was shown, the
            // rows shown after that one are still listed right after the head: rows that
            // joined the head pushed them out of it, or they lie beyond the limit. They
            // stay. A head that ends in a row that was not shown pulled it up from
            // beyond: rows left the listing, and the head is all that is known of it.
            const end = result.items[result.items.length - 1];
            const endKey = end === undefined ? undefined : keyOf(end);
            const last = prev.items.findIndex((item) => keyOf(item) === endKey);
            const tail =
              last < 0 ? [] : prev.items.slice(last + 1).filter((item) => !seen.has(keyOf(item)));
            if (tail.length > 0) {
              // Only the head was read again: keep the rest, and the cursor after it.
              return {
                ...prev,
                n: ask.n,
                items: [...result.items, ...tail],
                total: result.total,
                cut: Boolean(result.cut) || prev.cut,
                error: undefined,
              };
            }
          }
          return {
            key: askKey,
            n: ask.n,
            items: ask.mode === 'more' && same ? [...prev.items, ...result.items] : result.items,
            more: result.more,
            cursor: result.cursor,
            total: result.total,
            cut: Boolean(result.cut) || (ask.mode === 'more' && same && prev.cut),
            error: undefined,
            // A quiet refresh is not the person's doing: the notice they may not have
            // read yet stays.
            restarted:
              ask.mode === 'more'
                ? false
                : same && (ask.mode === 'first' || ask.quiet === true) && prev.restarted,
          };
        });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const failure = asApiError(error);
        if (failure.code === 'cursor_expired' && ask.mode === 'more') {
          // Start again from the first page, and say so (spec 9).
          setSettled((prev) =>
            prev?.key === askKey ? { ...prev, restarted: true, error: undefined } : prev,
          );
          setAsk((a) => ({ key: a.key, n: a.n + 1, mode: 'first' }));
          return;
        }
        if (ask.quiet) {
          quietFailure(failure);
          // The list stays as it is shown; only the asking is over.
          setSettled((prev) => (prev?.key === askKey ? { ...prev, n: ask.n } : prev));
          return;
        }
        setSettled((prev) => ({
          key: askKey,
          n: ask.n,
          items: prev?.key === askKey ? prev.items : [],
          more: prev?.key === askKey ? prev.more : false,
          cursor: prev?.key === askKey ? prev.cursor : undefined,
          total: prev?.key === askKey ? prev.total : undefined,
          cut: prev?.key === askKey ? prev.cut : false,
          error: failure,
          restarted: false,
        }));
      },
    );
    return () => {
      controller.abort();
    };
  }, [ask, key, fetch]);

  const current = settled?.key === key ? settled : null;
  const shown = current?.items.length ?? 0;
  const cursor = current?.cursor;
  const loadMore = useCallback(() => {
    if (!cursor) return;
    setAsk((a) => ({ key: a.key, n: a.n + 1, mode: 'more', cursor }));
  }, [cursor]);
  const reload = useCallback(() => {
    setAsk((a) => ({ key: a.key, n: a.n + 1, mode: 'first' }));
  }, []);
  const pending = key !== null && current?.n !== ask.n;
  // A refresh never cuts short the first page, More or another refresh: it would abort
  // them, and a slow server would then never answer one.
  const refresh = useCallback(() => {
    if (pending) return;
    setAsk((a) => ({
      key: a.key,
      n: a.n + 1,
      mode: 'refresh',
      limit: Math.min(Math.max(shown, 1), maxLimit),
    }));
  }, [pending, shown, maxLimit]);
  const quietly = !pending && current !== null && current.error === undefined;
  const refreshQuietly = useCallback(() => {
    if (!quietly) return;
    setAsk((a) => ({
      key: a.key,
      n: a.n + 1,
      mode: 'refresh',
      limit: Math.min(Math.max(shown, pageSize, 1), maxLimit),
      quiet: true,
    }));
  }, [quietly, shown, pageSize, maxLimit]);
  const refreshingQuietly = pending && ask.quiet === true;
  const asking = ask.n;
  const cancelQuiet = useCallback(() => {
    if (!refreshingQuietly) return;
    quietCall.current?.abort();
    // The list stays as it is shown; only the asking is over.
    setSettled((prev) => (prev ? { ...prev, n: asking } : prev));
  }, [refreshingQuietly, asking]);

  return {
    items: current?.items ?? NO_ITEMS,
    total: current?.total,
    more: current?.more ?? false,
    cut: current?.cut ?? false,
    loading: pending && ask.mode === 'first',
    loadingMore: pending && ask.mode === 'more',
    error: pending && ask.mode !== 'refresh' ? undefined : current?.error,
    restarted: current?.restarted ?? false,
    loadMore,
    reload,
    refresh,
    refreshQuietly,
    refreshingQuietly,
    cancelQuiet,
  };
}
