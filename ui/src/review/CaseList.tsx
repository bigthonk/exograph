// Authorized paginated list of captured correction cases on the Review page so a
// fresh authorized client can open and revisit decision reviews directly.
// Renders nothing when capture is disabled or the caller lacks case read access (404).

import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { CaseListItem, CaseListPage } from '../api/cases';
import { ApiError } from '../api/client';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { useKeyboard } from '../keyboard/context';
import { shortId } from './caseReview';

const LINK = 'font-medium text-accent underline underline-offset-2';
const LIST_LIMIT = 20;

function caseHref(current: URLSearchParams, item: CaseListItem): string {
  const next = new URLSearchParams();
  const kind = current.get('kind');
  if (kind) next.set('kind', kind);
  next.set('vault', item.prior.vault);
  next.set('note', item.prior.note);
  if (item.prior.line_id) next.set('line', item.prior.line_id);
  if (item.correction.revision.line_id) {
    next.set('correction', item.correction.revision.line_id);
  }
  next.set('event', item.event);
  return `/review?${next.toString()}`;
}

export function CaseList({ onHasCases }: { onHasCases?: (hasCases: boolean) => void } = {}) {
  const api = useApi();
  const session = useReadySession();
  const { overlayOpen } = useKeyboard();
  const [params] = useSearchParams();
  const sessionKey = JSON.stringify([session.mode, session.caller, session.vaults]);
  const [loaded, setLoaded] = useState<{
    sessionKey: string;
    pages: CaseListPage[];
    error: string | null;
  }>({ sessionKey, pages: [], error: null });
  const [moreError, setMoreError] = useState<string | null>(null);
  const [reloadingFromStart, setReloadingFromStart] = useState(false);
  const [restarted, setRestarted] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const listKey = `${String(attempt)}:${sessionKey}`;
  const listKeyRef = useRef(listKey);
  const pendingRestartRef = useRef(false);
  const loadingMoreRef = useRef<AbortController | null>(null);
  const loadMoreRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    listKeyRef.current = listKey;
  }, [listKey]);

  useEffect(() => {
    const casesApi = api.cases;
    if (!casesApi) return;
    loadingMoreRef.current?.abort();
    loadingMoreRef.current = null;
    const controller = new AbortController();
    void casesApi
      .listCases({ limit: LIST_LIMIT }, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return;
        setLoadingMore(false);
        setMoreError(null);
        setReloadingFromStart(false);
        if (pendingRestartRef.current) {
          pendingRestartRef.current = false;
          setRestarted(true);
        }
        setLoaded({ sessionKey, pages: [result], error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setLoadingMore(false);
        setReloadingFromStart(false);
        pendingRestartRef.current = false;
        if (err instanceof ApiError && err.code === 'not_found') {
          setLoaded({ sessionKey, pages: [], error: null });
          return;
        }
        setLoaded({
          sessionKey,
          pages: [],
          error:
            err instanceof ApiError ? err.message : 'Revision cases are currently unavailable.',
        });
      });
    return () => {
      controller.abort();
      loadingMoreRef.current?.abort();
      loadingMoreRef.current = null;
    };
  }, [api.cases, attempt, sessionKey]);

  const cancelLoadMore = useCallback(() => {
    loadingMoreRef.current?.abort();
    loadingMoreRef.current = null;
    setLoadingMore(false);
    loadMoreRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!loadingMore || overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== 'Escape') return;
      event.preventDefault();
      cancelLoadMore();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [cancelLoadMore, loadingMore, overlayOpen]);

  // Never show pages or errors belonging to a previous session during an in-place switch.
  const sameSession = loaded.sessionKey === sessionKey;
  const pages = sameSession ? loaded.pages : [];
  const error = sameSession ? loaded.error : null;

  const hasCases = !error && pages.some((page) => page.cases.length > 0);
  useEffect(() => {
    onHasCases?.(hasCases);
  }, [hasCases, onHasCases]);

  const firstPage = pages[0];
  const lastPage = pages.at(-1);

  const loadMore = async () => {
    const casesApi = api.cases;
    if (!casesApi || !lastPage?.more || !lastPage.cursor || loadingMoreRef.current) return;
    const activeKey = listKeyRef.current;
    const activeSessionKey = sessionKey;
    const controller = new AbortController();
    loadingMoreRef.current = controller;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const next = await casesApi.listCases(
        { cursor: lastPage.cursor, limit: LIST_LIMIT },
        { signal: controller.signal },
      );
      if (controller.signal.aborted || listKeyRef.current !== activeKey) return;
      setLoaded((prev) =>
        prev.sessionKey === activeSessionKey
          ? { sessionKey: activeSessionKey, pages: [...prev.pages, next], error: null }
          : prev,
      );
      setRestarted(false);
    } catch (err) {
      if (controller.signal.aborted || listKeyRef.current !== activeKey) return;
      if (err instanceof ApiError) {
        if (err.code === 'cursor_expired') {
          // Clear obsolete pages and expired cursor immediately; announce reload
          // only once the replacement first page actually settles.
          pendingRestartRef.current = true;
          setRestarted(false);
          setReloadingFromStart(true);
          setLoaded({ sessionKey: activeSessionKey, pages: [], error: null });
          setAttempt((n) => n + 1);
          return;
        }
        if (err.code === 'not_found') {
          setLoaded({ sessionKey: activeSessionKey, pages: [], error: null });
          return;
        }
        setMoreError(err.message);
      } else {
        setMoreError('Could not load more revision cases.');
      }
    } finally {
      if (loadingMoreRef.current === controller) {
        loadingMoreRef.current = null;
        setLoadingMore(false);
      }
    }
  };

  if (error) {
    return (
      <section
        aria-label="Captured decision review cases"
        className="mb-6 rounded-lg border border-danger bg-danger-soft p-4 text-sm text-danger"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p role="alert">Decision review cases unavailable: {error}</p>
          <Button
            variant="secondary"
            onClick={() => {
              loadingMoreRef.current?.abort();
              loadingMoreRef.current = null;
              setLoadingMore(false);
              setLoaded({ sessionKey, pages: [], error: null });
              setRestarted(false);
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </Button>
        </div>
      </section>
    );
  }

  const allCases: CaseListItem[] = [];
  const seen = new Set<string>();
  let complete = true;
  const incompleteReasons = new Set<string>();
  let gap: string | undefined;
  for (const page of pages) {
    if (!page.complete) {
      complete = false;
      for (const reason of page.incomplete_reasons ?? []) incompleteReasons.add(reason);
      if (page.gap) gap = page.gap;
    }
    for (const item of page.cases) {
      if (seen.has(item.event)) continue;
      seen.add(item.event);
      allCases.push(item);
    }
  }

  if (reloadingFromStart && sameSession) {
    return (
      <section
        aria-label="Captured decision review cases"
        className="mb-6 rounded-lg border border-line bg-surface p-4 text-sm text-fg-muted shadow-sm"
      >
        <p role="status">
          The case list or your access changed while paging; reloading from page 1…
        </p>
      </section>
    );
  }

  if (!firstPage || (allCases.length === 0 && complete)) return null;

  return (
    <section
      aria-labelledby="captured-cases-title"
      className="mb-6 flex flex-col gap-3 rounded-lg border border-line bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="captured-cases-title" className="text-base font-semibold text-fg">
          Decision review cases ({String(allCases.length)}
          {lastPage?.more ? '+' : ''})
        </h2>
        <span className="text-xs text-fg-muted">
          {firstPage.project} · {firstPage.scope}
        </span>
      </div>

      {restarted ? (
        <p
          role="status"
          className="rounded-sm border border-warning bg-warning-soft px-3 py-2 text-xs text-warning"
        >
          The case list or your access changed while paging; reloaded from page 1.
        </p>
      ) : null}

      {!complete ? (
        <p
          role="status"
          className="rounded-sm border border-warning bg-warning-soft px-3 py-2 text-xs text-warning"
        >
          Store history is incomplete ({[...incompleteReasons].join(', ')}){gap ? ` — ${gap}` : ''}.
        </p>
      ) : null}

      {allCases.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {allCases.map((item) => (
            <li
              key={item.event}
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-surface-2 px-3 py-2 text-sm"
            >
              <div className="min-w-0 wrap-anywhere">
                <span className="font-medium text-fg">{item.prior.note}</span>{' '}
                <span className="font-mono text-xs text-fg-muted">
                  case {shortId(item.event, 10)} · commit {String(item.commit)} · recorded{' '}
                  {item.recorded_at}
                </span>
              </div>
              <Link className={LINK} to={caseHref(params, item)}>
                Open decision review
              </Link>
            </li>
          ))}
        </ul>
      ) : null}

      {lastPage?.more ? (
        <div className="flex flex-col gap-2">
          {moreError ? (
            <p role="alert" className="text-xs text-danger">
              Could not load more cases: {moreError}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              ref={loadMoreRef}
              variant="secondary"
              onClick={loadingMore ? cancelLoadMore : () => void loadMore()}
            >
              {loadingMore ? 'Cancel' : 'Load more cases'}
            </Button>
            {loadingMore ? (
              <span role="status" className="text-xs text-fg-muted">
                Loading more cases… Press Escape to cancel.
              </span>
            ) : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
