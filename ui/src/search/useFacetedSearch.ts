// Runs search for the faceted view: paging continues until 20 client-filtered hits or
// 5 pages (design spec section 8.2). cursor_expired restarts from the first page. A
// refresh, for a memory that changed under the open page, runs the search shown again
// without the loading state.

import { useCallback, useEffect, useRef, useState } from 'react';

import { quietFailure } from '../live/changes';

import { ApiError } from '../api/client';
import type { Hit, SearchResult, Unindexed } from '../api/generated';
import { useApi } from '../app/session-context';
import { filterHits } from './filters';
import { hasClientFilter, toSearchArgs, type SearchState } from './grammar';

const PAGE = 20;
const MATCH_TARGET = 20;
const MAX_PAGES = 5;

export interface FacetedSearch {
  hits: Hit[];
  scanned: number;
  result: SearchResult | undefined;
  error: ApiError | undefined;
  loading: boolean;
  restarted: boolean;
  reload: () => void;
  /**
   * Runs the search shown again, as many pages as were read, and puts the answer in
   * place of the hits when it arrives. The hits stay meanwhile, and stay if it fails.
   * Nothing while a search is under way or failed: that one answers, or the person asks.
   * Nor while an earlier refresh is on its way, which is left to finish.
   */
  refresh: () => void;
  /** How many refreshes have come back: the hits may be others since the last one. */
  refreshes: number;
  more: () => void;
  /** How many of the server's pages the hits are from. */
  pages: number;
}

interface Acc {
  hits: Hit[];
  scanned: number;
  result: SearchResult | undefined;
  cursor: string | undefined;
  pages: number;
}

interface Settled {
  key: string;
  acc: Acc;
  error: ApiError | undefined;
}

const EMPTY_ACC: Acc = { hits: [], scanned: 0, result: undefined, cursor: undefined, pages: 0 };

function uniqueBy<T>(items: T[], key: (item: T) => string): T[] {
  const seen = new Set<string>();
  const kept: T[] = [];
  for (const item of items) {
    const id = key(item);
    if (seen.has(id)) continue;
    seen.add(id);
    kept.push(item);
  }
  return kept;
}

function mergeUnindexed(
  prev: Unindexed | undefined,
  next: Unindexed | undefined,
): Unindexed | undefined {
  if (!prev) return next;
  if (!next) return prev;
  const repos = [...new Set([...(prev.repos ?? []), ...(next.repos ?? [])])];
  return {
    ...(repos.length > 0 ? { repos } : {}),
    ...(prev.notes || next.notes ? { notes: true as const } : {}),
  };
}

/** Keeps banners from every page. A later page must not hide an earlier omission. */
function mergeResult(prev: SearchResult | undefined, page: SearchResult): SearchResult {
  if (!prev) return page;
  const skipped = uniqueBy(
    [...(prev.skipped ?? []), ...(page.skipped ?? [])],
    (item) => `${item.scope}\n${item.filter}`,
  );
  const partial = uniqueBy([...(prev.partial ?? []), ...(page.partial ?? [])], (item) =>
    JSON.stringify(item),
  );
  const resolved = uniqueBy(
    [...(prev.resolved ?? []), ...(page.resolved ?? [])],
    (item) => `${item.repo}\n${item.input}\n${item.commit}`,
  );
  const unindexed = mergeUnindexed(prev.unindexed, page.unindexed);
  return {
    ...page,
    ...(skipped.length > 0 ? { skipped } : {}),
    ...(partial.length > 0 ? { partial } : {}),
    ...(resolved.length > 0 ? { resolved } : {}),
    ...(unindexed ? { unindexed } : {}),
    ...(prev.cut || page.cut ? { cut: true as const } : {}),
    ...(prev.match === 'partial' || page.match === 'partial' ? { match: 'partial' as const } : {}),
  };
}

async function fetchPages(
  api: ReturnType<typeof useApi>,
  state: SearchState,
  from: Acc,
  signal: AbortSignal,
  onRead?: (acc: Acc) => void,
): Promise<Acc> {
  const client = hasClientFilter(state);
  const matchedBefore = from.hits.length;
  const pagesBefore = from.pages;
  let next = from;
  while (!signal.aborted) {
    const args = toSearchArgs(state, {
      limit: PAGE,
      ...(next.cursor ? { cursor: next.cursor } : {}),
    });
    if (!args) break;
    const answer = await api.call('search', args, { signal });
    const pageHits = answer.hits ?? [];
    const kept = filterHits(pageHits, state);
    next = {
      hits: [...next.hits, ...kept],
      scanned: next.scanned + pageHits.length,
      result: mergeResult(next.result, answer),
      cursor: answer.more ? answer.cursor : undefined,
      pages: next.pages + 1,
    };
    onRead?.(next);
    const enough =
      !client ||
      next.hits.length - matchedBefore >= MATCH_TARGET ||
      next.pages - pagesBefore >= MAX_PAGES;
    if (!answer.more || enough) break;
  }
  return next;
}

/**
 * Reads from the first page on, until `pages` have been read or there are no more.
 * `onRead` hears of what there is after each page, for when the next one fails.
 */
async function fetchAsFar(
  api: ReturnType<typeof useApi>,
  state: SearchState,
  pages: number,
  signal: AbortSignal,
  onRead?: (acc: Acc) => void,
): Promise<Acc> {
  let acc = await fetchPages(api, state, EMPTY_ACC, signal, onRead);
  while (acc.cursor && acc.pages < pages && !signal.aborted) {
    acc = await fetchPages(api, state, acc, signal, onRead);
  }
  return acc;
}

/**
 * What was read of a listing that then failed. It has no More: that would go on past the
 * failure, and without the wait the server may have asked for. Try again reads it all.
 */
function asFarAsRead(acc: Acc): Acc {
  return {
    ...acc,
    result: acc.result && { ...acc.result, more: false },
    cursor: undefined,
  };
}

function asApiError(cause: unknown): ApiError {
  return cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
}

/**
 * `pages` is how many to read at first: more than one for a search gone back to. The same
 * search with another `visit` is read anew.
 */
export function useFacetedSearch(
  state: SearchState | null,
  pages: number,
  visit: number,
): FacetedSearch {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [restarted, setRestarted] = useState(false);
  const request = state === null ? null : JSON.stringify({ state, generation, pages, visit });
  const stateKey = state === null ? null : JSON.stringify(state);
  const [seenState, setSeenState] = useState(stateKey);
  const [settled, setSettled] = useState<Settled | null>(null);
  const requestRef = useRef(request);
  const restartedRef = useRef(false);
  const moreAbort = useRef<AbortController | null>(null);
  const refreshAbort = useRef<AbortController | null>(null);
  const [refreshes, setRefreshes] = useState(0);

  if (stateKey !== seenState) {
    setSeenState(stateKey);
    setRestarted(false);
  }

  useEffect(() => {
    requestRef.current = request;
  }, [request]);

  useEffect(() => {
    restartedRef.current = false;
  }, [stateKey]);

  useEffect(() => {
    moreAbort.current?.abort();
    moreAbort.current = null;
    refreshAbort.current?.abort();
    refreshAbort.current = null;
    if (request === null || state === null) return;
    const controller = new AbortController();
    let read = EMPTY_ACC;
    void fetchAsFar(api, state, pages, controller.signal, (acc) => {
      read = acc;
    }).then(
      (acc) => {
        if (controller.signal.aborted) return;
        setSettled({ key: request, acc, error: undefined });
      },
      (cause: unknown) => {
        if (controller.signal.aborted) return;
        if (cause instanceof DOMException && cause.name === 'AbortError') return;
        const apiError = asApiError(cause);
        if (apiError.code === 'cursor_expired') {
          if (restartedRef.current) {
            setSettled({ key: request, acc: asFarAsRead(read), error: apiError });
            return;
          }
          restartedRef.current = true;
          setRestarted(true);
          setGeneration((g) => g + 1);
          return;
        }
        setSettled({ key: request, acc: asFarAsRead(read), error: apiError });
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, pages, request, state]);

  const reload = useCallback(() => {
    restartedRef.current = false;
    setRestarted(false);
    setGeneration((g) => g + 1);
  }, []);

  const more = useCallback(() => {
    if (request === null || state === null) return;
    const current = settled?.key === request ? settled.acc : null;
    if (!current?.cursor) return;
    moreAbort.current?.abort();
    // More goes on from the hits shown: a refresh of them would be put under it.
    refreshAbort.current?.abort();
    refreshAbort.current = null;
    const controller = new AbortController();
    moreAbort.current = controller;
    const over = () => {
      if (moreAbort.current === controller) moreAbort.current = null;
    };
    const started = request;
    void fetchPages(api, state, current, controller.signal).then(
      (acc) => {
        over();
        if (controller.signal.aborted || requestRef.current !== started) return;
        setSettled({ key: started, acc, error: undefined });
      },
      (cause: unknown) => {
        over();
        if (controller.signal.aborted || requestRef.current !== started) return;
        if (cause instanceof DOMException && cause.name === 'AbortError') return;
        const apiError = asApiError(cause);
        if (apiError.code === 'cursor_expired') {
          if (restartedRef.current) {
            setSettled({ key: started, acc: current, error: apiError });
            return;
          }
          restartedRef.current = true;
          setRestarted(true);
          setGeneration((g) => g + 1);
          return;
        }
        setSettled({ key: started, acc: current, error: apiError });
      },
    );
  }, [api, request, settled, state]);

  const refresh = useCallback(() => {
    if (request === null || state === null) return;
    const shown = settled?.key === request && settled.error === undefined ? settled.acc : null;
    if (shown === null) return;
    // A refresh on its way is left to finish: starting over at each reading would keep
    // a slow answer away for as long as writes go on landing. More on its way goes on
    // from the hits shown, and its answer would put them back over a refresh.
    if (refreshAbort.current || moreAbort.current) return;
    const controller = new AbortController();
    refreshAbort.current = controller;
    const over = () => {
      if (refreshAbort.current === controller) refreshAbort.current = null;
    };
    const started = request;
    void fetchAsFar(api, state, shown.pages, controller.signal).then(
      (acc) => {
        over();
        if (controller.signal.aborted || requestRef.current !== started) return;
        // Only over the hits it was asked for, and not over a failure shown since: More
        // may have added to them, or failed.
        setSettled((prev) =>
          prev?.key === started && prev.acc === shown && prev.error === undefined
            ? { key: started, acc, error: undefined }
            : prev,
        );
        setRefreshes((n) => n + 1);
      },
      (cause: unknown) => {
        // The hits shown stay; the next change, or the person, asks again.
        over();
        if (!controller.signal.aborted) quietFailure(cause);
      },
    );
  }, [api, request, settled, state]);

  if (request === null) {
    return {
      // One list for "no hits", so the page can tell when the hits changed.
      hits: EMPTY_ACC.hits,
      scanned: 0,
      result: undefined,
      error: undefined,
      loading: false,
      restarted: false,
      reload,
      refresh,
      refreshes,
      more,
      pages: 0,
    };
  }
  const current = settled?.key === request ? settled : null;
  return {
    hits: current ? current.acc.hits : (settled?.acc.hits ?? EMPTY_ACC.hits),
    scanned: current ? current.acc.scanned : (settled?.acc.scanned ?? 0),
    result: current ? current.acc.result : settled?.acc.result,
    error: current?.error,
    loading: current === null,
    restarted,
    reload,
    refresh,
    refreshes,
    more,
    pages: current ? current.acc.pages : 0,
  };
}
