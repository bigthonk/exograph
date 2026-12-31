import { useEffect, useRef, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router';

import { ApiError } from '../../api/client';
import { useReadySession, useSession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ErrorState, LoadingState } from '../../components/states';
import { publishMemoryChange, quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { AccessChanged, explainGap, LIMITS } from '../transfers';
import { ValueView } from '../value';
import { TransferRow } from './TransferRow';
import { loadImpact, placeKey, viewerKey, type ImpactReport } from './report';

const PAGE = 10;

function Findings({ report }: { report: ImpactReport }) {
  const [params, setParams] = useSearchParams();
  const filter = params.get('evidence');
  const kind = filter === 'citation' || filter === 'read' || filter === 'action' ? filter : '';
  const state = useLocation().state as { shown?: number } | null;
  const limit = state?.shown ?? PAGE;
  const list = useRef<HTMLOListElement>(null);
  const nextRow = useRef<number | null>(null);
  useEffect(() => {
    if (nextRow.current === null) return;
    const row = list.current?.children[nextRow.current];
    nextRow.current = null;
    if (row instanceof HTMLElement) row.focus();
  }, [limit]);
  const { transfers, gaps } = report;
  const items = transfers.filter((t) => !kind || t.kind === kind);
  const citations = transfers.filter((t) => t.kind === 'citation').length;
  const actions = transfers.filter((t) => t.kind === 'action').length;
  return (
    <div className="space-y-6">
      <section aria-labelledby="transfers" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="transfers" className="text-lg text-fg">
            Knowledge transfers
          </h2>
          <label className="flex items-center gap-2 text-sm text-fg-muted">
            Evidence type
            <select
              className="min-h-9 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
              value={kind}
              onChange={(event) => {
                const next = new URLSearchParams(params);
                if (event.target.value) next.set('evidence', event.target.value);
                else next.delete('evidence');
                setParams(next);
              }}
            >
              <option value="">All records</option>
              <option value="citation">Citations</option>
              <option value="action">Linked actions</option>
              <option value="read">Recorded reads</option>
            </select>
          </label>
        </div>
        <p className="text-md text-fg">
          Citations {citations || (report.writesUnknown ? 'unknown' : 0)} · Linked actions{' '}
          {actions || (report.writesUnknown ? 'unknown' : 0)} · Recorded reads{' '}
          {transfers.length - citations - actions || (report.readsUnknown ? 'unknown' : 0)}
        </p>
        <p className="text-sm text-fg-muted">
          Partial coverage. A read and a later citation are separate records. Retries count once.
          The filter changes the list only.
        </p>
        <details className="rounded-lg border border-line p-3 text-sm text-fg-muted">
          <summary className="cursor-pointer font-medium text-fg">
            What the records can show
          </summary>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {LIMITS.map((text) => (
              <li key={text}>{text}</li>
            ))}
            {gaps.map((gap) => (
              <li key={gap.reason}>{explainGap(gap)}</li>
            ))}
            {report.afterCutoff && (
              <li>
                Some server records are later than this view’s cutoff. Check the clock or refresh.
              </li>
            )}
            {report.hasStamps && (
              <li>
                Transfers dated only by a line stamp are listed but excluded from timed metrics.
              </li>
            )}
          </ul>
        </details>
        {items.length ? (
          <>
            <ol ref={list} aria-label="Knowledge transfers" className="space-y-3">
              {items.slice(0, limit).map((t) => (
                <TransferRow key={t.id} transfer={t} report={report} />
              ))}
            </ol>
            {items.length > limit && (
              <Button
                onClick={() => {
                  nextRow.current = limit;
                  setParams(params, { replace: true, state: { shown: limit + PAGE } });
                }}
              >
                Show more transfers
              </Button>
            )}
          </>
        ) : (
          <p role="status">
            {transfers.length
              ? 'No transfers match this evidence type.'
              : 'No transfers could be verified from the available records.'}
          </p>
        )}
      </section>
      <ValueView
        report={report.metrics}
        wordsOf={(place) => report.records.get(placeKey(place))?.words}
      />
    </div>
  );
}

function Reading() {
  const { api, retry } = useSession();
  const viewer = useReadySession();
  const [result, setResult] = useState<ImpactReport | Error>();
  const refresh = useRef<() => void>(() => {});
  const reload = () => {
    refresh.current();
  };
  useMemoryRefresh(reload);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    // Keep the current rows mounted on a routine refresh. Coalesce news that
    // arrives mid-load into one more reading without starving a slow server.
    let busy = false;
    let again = false;
    const pending = () => again && !signal.aborted;
    async function read() {
      if (busy) {
        again = true;
        return;
      }
      busy = true;
      do {
        again = false;
        try {
          const report = await loadImpact(api, viewer, signal);
          if (!signal.aborted) setResult(report);
        } catch (error) {
          if (signal.aborted) return;
          quietFailure(error);
          setResult(error instanceof Error ? error : new Error('Could not load knowledge reuse.'));
          if (error instanceof AccessChanged) break;
          if (error instanceof ApiError && error.retryAfter) {
            if (pending()) publishMemoryChange('look');
            break;
          }
        }
      } while (pending());
      busy = false;
    }
    refresh.current = () => {
      void read();
    };
    void read();
    return () => {
      controller.abort();
    };
  }, [api, viewer]);
  if (!result) return <LoadingState label="Checking knowledge transfers" />;
  if (result instanceof Error)
    return <ErrorState error={result} onRetry={result instanceof AccessChanged ? retry : reload} />;
  return <Findings report={result} />;
}

export function Impact() {
  const viewer = useReadySession();
  // Do not retain either side, the animation, or totals across an access change.
  return <Reading key={viewerKey(viewer)} />;
}
