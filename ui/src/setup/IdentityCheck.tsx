import { useEffect, useRef, useState } from 'react';

import type { ApiError } from '../api/client';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { ErrorState } from '../components/states';
import {
  compareIdentities,
  distinctObservedWriters,
  formatChain,
  IDENTITY_PROMPT,
  parseCallerObservation,
  type ComparisonVerdict,
  type IdentityComparison,
  type ObservationSource,
  type ObservedWriterOption,
  type ParsedObservation,
} from './identity';
import { Prompt } from './Prompt';

const FIELD = 'w-full rounded-md border border-line-control bg-surface-2 p-3 font-mono text-mono';
const SELECT = 'min-h-9 max-w-full rounded-md border border-line-control bg-surface-2 px-3 text-md';

type SlotState = {
  text: string;
  source: ObservationSource;
  sourceDetail: string;
  observedKey: string;
};

const EMPTY_SLOT: SlotState = {
  text: '',
  source: 'report',
  sourceDetail: 'Self-reported paste',
  observedKey: '',
};

function verdictTone(verdict: ComparisonVerdict): string {
  switch (verdict) {
    case 'same_actor':
    case 'unverified':
      return 'text-warning';
    case 'shared_owner_distinct_agents':
      return 'text-success';
    case 'independent_principals':
      return 'text-accent';
    case 'missing':
      return 'text-fg-muted';
  }
}

function ObservationSummary({
  label,
  observation,
}: {
  label: string;
  observation: ParsedObservation;
}) {
  if (observation.status === 'ok') {
    const { record } = observation;
    const ownerEntries = Object.entries(record.owners);
    return (
      <div className="rounded-md border border-line bg-surface-2 p-3 text-sm">
        <p className="font-medium text-fg">{label}</p>
        <p className="font-mono">{formatChain(record.chain)}</p>
        <p className="text-fg-muted">
          Actor: <span className="font-mono">{record.actor}</span> · Trust:{' '}
          <span className="font-mono">{record.identity_trust}</span> · Source: {record.sourceDetail}
        </p>
        <p className="text-fg-muted">
          Owners:{' '}
          {ownerEntries.length > 0
            ? ownerEntries.map(([agent, owner]) => `${agent} → ${owner}`).join(', ')
            : record.hasOwners
              ? 'none'
              : 'not reported'}
        </p>
      </div>
    );
  }
  return (
    <div className="rounded-md border border-line bg-surface-2 p-3 text-sm">
      <p className="font-medium text-fg">{label}</p>
      <p className="text-fg-muted">{observation.message}</p>
    </div>
  );
}

function Result({ comparison }: { comparison: IdentityComparison }) {
  return (
    <section
      aria-label="Identity comparison result"
      className="space-y-3 rounded-md border border-line p-4"
    >
      <h3 className={`font-semibold ${verdictTone(comparison.verdict)}`}>{comparison.headline}</h3>
      <p>{comparison.summary}</p>
      <p>{comparison.guidance}</p>
      {comparison.notes.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-fg-muted">
          {comparison.notes.map((note, index) => (
            <li key={`${note}-${index}`}>{note}</li>
          ))}
        </ul>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <ObservationSummary label="First assistant" observation={comparison.first} />
        <ObservationSummary label="Second assistant" observation={comparison.second} />
      </div>
      <div className="space-y-1 border-t border-line pt-3 text-sm text-fg-muted">
        <p>{comparison.trustExplanation}</p>
        <p>{comparison.evidenceExplanation}</p>
        <p>{comparison.limitations}</p>
      </div>
    </section>
  );
}

export function IdentityCheck() {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="Identity comparison" className="space-y-3 border-t border-line pt-5">
      <h2 className="text-lg">Optional · Compare two assistant identities</h2>
      {open ? (
        <ComparePanel
          onCancel={() => {
            setOpen(false);
          }}
        />
      ) : (
        <>
          <p className="text-sm text-fg-muted">
            Check whether two client configurations operate as the same actor, distinct agents for
            one owner, or independent principals. Read-only; never asks for credentials.
          </p>
          <Button
            onClick={() => {
              setOpen(true);
            }}
          >
            Compare two assistant identities
          </Button>
        </>
      )}
    </section>
  );
}

function ComparePanel({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const { mode, caller } = useReadySession();
  const [first, setFirst] = useState<SlotState>(EMPTY_SLOT);
  const [second, setSecond] = useState<SlotState>(EMPTY_SLOT);
  const [compared, setCompared] = useState<IdentityComparison | null>(null);
  const [loadingObserved, setLoadingObserved] = useState(false);
  const [observed, setObserved] = useState<ObservedWriterOption[] | null>(null);
  const [observedStatus, setObservedStatus] = useState('');
  const [observedError, setObservedError] = useState<ApiError | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  async function loadObservedWriters() {
    if (loadingObserved) return;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoadingObserved(true);
    setObservedError(null);
    setObservedStatus('Reading observed writers from vaults you can read…');
    try {
      const activity = await api.get('activity', { limit: 50 }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      const options = distinctObservedWriters(activity.writes);
      setObserved(options);
      if (options.length === 0) {
        setObservedStatus(
          'No recorded assistant writes found in vaults you can read. Missing server activity does not prove identities are distinct; use the read-only status prompt below.',
        );
      } else {
        setObservedStatus(
          `Loaded ${options.length} recorded writer ${options.length === 1 ? 'identity' : 'identities'} from readable vaults${activity.cut ? ' (list was shortened by the server response cap)' : ''}.`,
        );
      }
    } catch (error: unknown) {
      if (controller.signal.aborted) return;
      const apiError = error as ApiError;
      if (apiError.code === 'not_indexed') {
        setObservedStatus(
          'The vault index is not ready, so recorded writers are unavailable right now. Retry shortly or paste read-only status replies below.',
        );
      } else {
        setObservedStatus('');
        setObservedError(apiError);
      }
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
        setLoadingObserved(false);
      }
    }
  }

  function applyObserved(target: 'first' | 'second', key: string) {
    if (!key) {
      if (target === 'first') setFirst(EMPTY_SLOT);
      else setSecond(EMPTY_SLOT);
      setCompared(null);
      return;
    }
    const match = observed?.find((item) => item.key === key);
    if (!match) return;
    const next: SlotState = {
      text: match.payload,
      source: 'observed',
      sourceDetail: `Server-observed write in ${match.vault}`,
      observedKey: key,
    };
    if (target === 'first') setFirst(next);
    else setSecond(next);
    setCompared(null);
  }

  function runComparison() {
    const a = parseCallerObservation(first.text, first.source, first.sourceDetail);
    const b = parseCallerObservation(second.text, second.source, second.sourceDetail);
    setCompared(compareIdentities(a, b));
  }

  return (
    <>
      <p>
        This read-only check compares caller identities separately from the shared-note marker.
        Signed in as <code>{caller.actor}</code> (
        {mode === 'hosted' ? 'hosted · credential' : 'local'}). Intentional shared setups are
        allowed; never paste tokens, credentials or private transcripts.
      </p>
      <p>
        Send this read-only prompt in a fresh chat with each assistant and paste each reply below.
      </p>
      <Prompt
        label="Identity check prompt"
        button="Copy identity prompt"
        prompt={IDENTITY_PROMPT}
      />
      <div className="space-y-2 rounded-md border border-line bg-surface-2 p-3">
        <p className="text-sm text-fg-muted">
          Optional: load recorded assistant authors from vaults you can read on this server to
          compare server-observed writes without pasting.
        </p>
        <Button
          aria-disabled={loadingObserved}
          onClick={() => {
            void loadObservedWriters();
          }}
        >
          Load observed writers
        </Button>
        {observedError ? <ErrorState error={observedError} /> : null}
        {observedStatus ? (
          <p role="status" className="text-sm text-fg-muted">
            {observedStatus}
          </p>
        ) : null}
        {observed && observed.length > 0 ? (
          <div className="grid gap-3 pt-1 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-sm">
              Use observed writer for first assistant
              <select
                className={SELECT}
                value={
                  observed.some((item) => item.key === first.observedKey) ? first.observedKey : ''
                }
                onChange={(event) => {
                  applyObserved('first', event.target.value);
                }}
              >
                <option value="">Choose an observed writer</option>
                {observed.map((option) => (
                  <option key={option.key} value={option.key}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-sm">
              Use observed writer for second assistant
              <select
                className={SELECT}
                value={
                  observed.some((item) => item.key === second.observedKey) ? second.observedKey : ''
                }
                onChange={(event) => {
                  applyObserved('second', event.target.value);
                }}
              >
                <option value="">Choose an observed writer</option>
                {observed.map((option) => (
                  <option key={option.key} value={option.key}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block">
          First assistant’s identity report
          <textarea
            className={FIELD}
            rows={4}
            value={first.text}
            onChange={(event) => {
              setFirst({
                text: event.target.value,
                source: 'report',
                sourceDetail: 'Self-reported paste',
                observedKey: '',
              });
              setCompared(null);
            }}
          />
        </label>
        <label className="block">
          Second assistant’s identity report
          <textarea
            className={FIELD}
            rows={4}
            value={second.text}
            onChange={(event) => {
              setSecond({
                text: event.target.value,
                source: 'report',
                sourceDetail: 'Self-reported paste',
                observedKey: '',
              });
              setCompared(null);
            }}
          />
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" onClick={runComparison}>
          Compare identities
        </Button>
        <Button
          onClick={() => {
            controllerRef.current?.abort();
            onCancel();
          }}
        >
          Cancel comparison
        </Button>
      </div>
      <div aria-live="polite">{compared ? <Result comparison={compared} /> : null}</div>
    </>
  );
}
