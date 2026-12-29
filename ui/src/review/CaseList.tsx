// Authorized list of captured correction cases on the Review page so a fresh
// authorized client can open and revisit decision reviews directly.
// Renders nothing when capture is disabled or the caller lacks case read access (404).

import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { CaseListPage } from '../api/cases';
import { ApiError } from '../api/client';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { shortId } from './caseReview';

const LINK = 'font-medium text-accent underline underline-offset-2';

function caseHref(current: URLSearchParams, item: CaseListPage['cases'][number]): string {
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

export function CaseList() {
  const api = useApi();
  const session = useReadySession();
  const [params] = useSearchParams();
  const [page, setPage] = useState<CaseListPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const sessionKey = JSON.stringify([session.mode, session.caller, session.vaults]);

  useEffect(() => {
    const casesApi = api.cases;
    if (!casesApi) return;
    const controller = new AbortController();
    void casesApi
      .listCases({ limit: 20 }, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return;
        setError(null);
        setPage(result);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.code === 'not_found') {
          setPage(null);
          setError(null);
          return;
        }
        setPage(null);
        setError(
          err instanceof ApiError ? err.message : 'Revision cases are currently unavailable.',
        );
      });
    return () => {
      controller.abort();
    };
  }, [api.cases, attempt, sessionKey]);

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
              setError(null);
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </Button>
        </div>
      </section>
    );
  }

  if (!page || (page.cases.length === 0 && page.complete)) return null;

  return (
    <section
      aria-labelledby="captured-cases-title"
      className="mb-6 flex flex-col gap-3 rounded-lg border border-line bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="captured-cases-title" className="text-base font-semibold text-fg">
          Decision review cases ({String(page.cases.length)}
          {page.more ? '+' : ''})
        </h2>
        <span className="text-xs text-fg-muted">
          {page.project} · {page.scope}
        </span>
      </div>

      {!page.complete ? (
        <p
          role="status"
          className="rounded-sm border border-warning bg-warning-soft px-3 py-2 text-xs text-warning"
        >
          Store history is incomplete ({(page.incomplete_reasons ?? []).join(', ')})
          {page.gap ? ` — ${page.gap}` : ''}.
        </p>
      ) : null}

      {page.cases.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {page.cases.map((item) => (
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
    </section>
  );
}
