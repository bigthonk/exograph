import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ErrorState, LoadingState } from '../../components/states';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { explainGap, LIMITS } from '../transfers';
import { ValueView } from '../value';
import { TransferRow } from './TransferRow';
import { loadImpact, placeKey, viewerKey, type ImpactReport } from './report';

const PAGE = 10;

function Findings({ report }: { report: ImpactReport }) {
  const [params, setParams] = useSearchParams();
  const filter = params.get('evidence');
  const kind = filter === 'citation' || filter === 'read' || filter === 'action' ? filter : '';
  const [limit, setLimit] = useState(PAGE);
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
              className="h-9 rounded-md border border-line-control bg-surface px-2 text-md text-fg"
              value={kind}
              onChange={(event) => {
                const next = new URLSearchParams(params);
                if (event.target.value) next.set('evidence', event.target.value);
                else next.delete('evidence');
                setParams(next);
                setLimit(PAGE);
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
          Citations {report.writesUnknown ? 'unknown' : citations} · Linked actions{' '}
          {report.writesUnknown ? 'unknown' : actions} · Recorded reads{' '}
          {report.readsUnknown ? 'unknown' : transfers.length - citations - actions}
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
            {report.hasStamps && (
              <li>
                Transfers dated only by a line stamp are listed but excluded from timed metrics.
              </li>
            )}
          </ul>
        </details>
        {items.length ? (
          <>
            <ol aria-label="Knowledge transfers" className="space-y-3">
              {items.slice(0, limit).map((t) => (
                <TransferRow key={t.id} transfer={t} report={report} />
              ))}
            </ol>
            {items.length > limit && (
              <Button
                onClick={() => {
                  setLimit(limit + PAGE);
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

function Reading({ reload }: { reload: () => void }) {
  const api = useApi();
  const viewer = useReadySession();
  const [result, setResult] = useState<ImpactReport | Error>();
  useMemoryRefresh(() => {
    if (result && !(result instanceof Error)) reload();
  });
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    loadImpact(api, viewer, signal).then(
      (report) => {
        if (!signal.aborted) setResult(report);
      },
      () => {
        if (!signal.aborted)
          setResult(new Error('Could not verify reuse with your current access.'));
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, viewer]);
  if (!result) return <LoadingState label="Checking knowledge transfers" />;
  if (result instanceof Error) return <ErrorState error={result} onRetry={reload} />;
  return <Findings report={result} />;
}

export function Impact() {
  const viewer = useReadySession();
  const [revision, setRevision] = useState(0);
  const reload = () => {
    setRevision((r) => r + 1);
  };
  // Do not retain either side, the animation, or totals across an access change.
  return <Reading key={viewerKey(viewer) + String(revision)} reload={reload} />;
}
