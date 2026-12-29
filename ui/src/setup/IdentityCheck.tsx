import { useEffect, useRef, useState } from 'react';

import type { ApiError } from '../api/client';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { ErrorState } from '../components/states';
import {
  compareIdentities,
  credentialRejectedObservation,
  describeOwners,
  distinctObservedWriters,
  formatChain,
  IDENTITY_PROMPT,
  looksLikeCredential,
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
  identityKey: string;
  rejectedCredential: boolean;
};

const EMPTY_SLOT: SlotState = {
  text: '',
  source: 'report',
  sourceDetail: 'Self-reported paste',
  observedKey: '',
  identityKey: '',
  rejectedCredential: false,
};

function verdictTone(verdict: ComparisonVerdict): string {
  switch (verdict) {
    case 'same_actor':
    case 'unverified':
      return 'text-warning';
    case 'shared_owner_distinct_agents':
      return 'text-success';
    case 'shared_principal_distinct_owners':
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
    return (
      <div className="rounded-md border border-line bg-surface-2 p-3 text-sm">
        <p className="font-medium text-fg">{label}</p>
        <p className="font-mono">{formatChain(record.chain)}</p>
        <p className="text-fg-muted">
          Actor: <span className="font-mono">{record.actor}</span> · Trust:{' '}
          <span className="font-mono">{record.identity_trust}</span> · Source: {record.sourceDetail}
        </p>
        <p className="text-fg-muted">Owners: {describeOwners(record)}</p>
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

export function IdentityCheck({ hasSharedCheck = false }: { hasSharedCheck?: boolean }) {
  const [open, setOpen] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const openerRef = useRef<HTMLButtonElement>(null);
  const focusTargetRef = useRef<'open' | 'close' | null>(null);

  useEffect(() => {
    const target = focusTargetRef.current;
    if (!target) return;
    focusTargetRef.current = null;
    if (target === 'open' && open) {
      headingRef.current?.focus();
    } else if (target === 'close' && !open) {
      openerRef.current?.focus();
    }
  }, [open]);

  return (
    <section aria-label="Identity comparison" className="space-y-3 border-t border-line pt-5">
      <h2 ref={headingRef} tabIndex={-1} className="text-lg">
        Optional · Compare two assistant identities
      </h2>
      {open ? (
        <ComparePanel
          hasSharedCheck={hasSharedCheck}
          onCancel={() => {
            focusTargetRef.current = 'close';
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
            ref={openerRef}
            onClick={() => {
              focusTargetRef.current = 'open';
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

function describeWindow(
  more: boolean,
  cut: boolean | undefined,
  skippedTruncated: number,
  skippedNonAssistant: number,
  skippedImplicit: number,
  skippedInvalid: number,
): string {
  const details: string[] = [];
  if (more) details.push('older writes beyond this page were not scanned');
  if (cut) details.push('response was shortened by the server response cap');
  if (skippedTruncated > 0) {
    details.push(
      `${skippedTruncated} truncated ${skippedTruncated === 1 ? 'entry' : 'entries'} skipped`,
    );
  }
  if (skippedNonAssistant > 0) {
    details.push(
      `${skippedNonAssistant} non-assistant ${skippedNonAssistant === 1 ? 'entry' : 'entries'} skipped`,
    );
  }
  if (skippedImplicit > 0) {
    details.push(
      `${skippedImplicit} implicit ${skippedImplicit === 1 ? 'entry' : 'entries'} skipped`,
    );
  }
  if (skippedInvalid > 0) {
    details.push(`${skippedInvalid} invalid ${skippedInvalid === 1 ? 'entry' : 'entries'} skipped`);
  }
  return details.length > 0 ? ` (${details.join('; ')})` : '';
}

function slotFromOption(option: ObservedWriterOption): SlotState {
  if (looksLikeCredential(option.payload)) {
    return { ...EMPTY_SLOT, rejectedCredential: true };
  }
  return {
    text: option.payload,
    source: 'observed',
    sourceDetail: `Server-observed write in ${option.vault}`,
    observedKey: option.key,
    identityKey: option.identityKey,
    rejectedCredential: false,
  };
}

function ObservedNote({
  id,
  button,
  onReplace,
}: {
  id: string;
  button: string;
  onReplace: () => void;
}) {
  return (
    <div className="space-y-2">
      <p id={id} className="text-sm text-fg-muted">
        This is the recorded writer chosen above. It cannot be edited here, so it stays a
        server-observed record.
      </p>
      <Button onClick={onReplace}>{button}</Button>
    </div>
  );
}

function ComparePanel({
  hasSharedCheck,
  onCancel,
}: {
  hasSharedCheck: boolean;
  onCancel: () => void;
}) {
  const api = useApi();
  const { mode, caller } = useReadySession();
  const [first, setFirst] = useState<SlotState>(EMPTY_SLOT);
  const [second, setSecond] = useState<SlotState>(EMPTY_SLOT);
  const slotsRef = useRef({ first: EMPTY_SLOT, second: EMPTY_SLOT });
  const [comparedInputs, setComparedInputs] = useState<{
    first: ParsedObservation;
    second: ParsedObservation;
  } | null>(null);
  const [loadingObserved, setLoadingObserved] = useState(false);
  const [observed, setObserved] = useState<ObservedWriterOption[] | null>(null);
  const [observedStatus, setObservedStatus] = useState('');
  const [observedError, setObservedError] = useState<ApiError | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const firstFieldRef = useRef<HTMLTextAreaElement>(null);
  const secondFieldRef = useRef<HTMLTextAreaElement>(null);
  const replacedRef = useRef<'first' | 'second' | null>(null);

  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  // The button that replaces a recorded writer leaves the page with it, so the focus goes on
  // to the field it made editable.
  useEffect(() => {
    const target = replacedRef.current;
    if (!target) return;
    replacedRef.current = null;
    (target === 'first' ? firstFieldRef : secondFieldRef).current?.focus();
  }, [first, second]);

  function setFirstSlot(next: SlotState) {
    slotsRef.current.first = next;
    setFirst(next);
  }

  function setSecondSlot(next: SlotState) {
    slotsRef.current.second = next;
    setSecond(next);
  }

  function reconcileObservedSlots(freshOptions?: ObservedWriterOption[]): {
    cleared: boolean;
    touchedObserved: boolean;
  } {
    let cleared = false;
    let touchedObserved = false;
    const byKey = freshOptions ? new Map(freshOptions.map((option) => [option.key, option])) : null;

    for (const [current, setter] of [
      [slotsRef.current.first, setFirstSlot],
      [slotsRef.current.second, setSecondSlot],
    ] as const) {
      if (current.source !== 'observed') continue;
      touchedObserved = true;
      const fresh = byKey?.get(current.observedKey);
      if (fresh) {
        setter(slotFromOption(fresh));
      } else {
        cleared = true;
        setter(EMPTY_SLOT);
      }
    }
    return { cleared, touchedObserved };
  }

  async function loadObservedWriters() {
    if (loadingObserved) return;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoadingObserved(true);
    setObservedError(null);
    setComparedInputs(null);
    setObservedStatus('Reading recent assistant writes from vaults you can read…');
    try {
      const activity = await api.get('activity', { limit: 50 }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      const summary = distinctObservedWriters(activity.writes);
      const { cleared, touchedObserved } = reconcileObservedSlots(summary.options);
      if (cleared || touchedObserved) setComparedInputs(null);
      setObserved(summary.options);
      const windowDetails = describeWindow(
        activity.more,
        activity.cut,
        summary.skippedTruncated,
        summary.skippedNonAssistant,
        summary.skippedImplicit,
        summary.skippedInvalid,
      );
      const staleNote = cleared
        ? ' Earlier server-observed selections no longer in this page were cleared.'
        : '';
      if (summary.options.length === 0) {
        if (summary.inspected === 0 && !activity.more && !activity.cut) {
          setObservedStatus(
            `No recorded assistant writes appeared in the latest activity page for vaults you can read. Missing server activity does not prove identities are distinct; use the read-only status prompt below.${staleNote}`,
          );
        } else {
          setObservedStatus(
            `No eligible complete assistant writer records were found in the latest ${summary.inspected} activity ${summary.inspected === 1 ? 'entry' : 'entries'}${windowDetails}. Paste read-only status replies below.${staleNote}`,
          );
        }
      } else {
        setObservedStatus(
          `Loaded ${summary.options.length} observed writer ${summary.options.length === 1 ? 'entry' : 'entries'} (${summary.distinctIdentities} distinct ${summary.distinctIdentities === 1 ? 'identity' : 'identities'}) from the latest ${summary.inspected} activity ${summary.inspected === 1 ? 'entry' : 'entries'}${windowDetails}.${staleNote}`,
        );
      }
    } catch (error: unknown) {
      if (controller.signal.aborted) return;
      setObserved(null);
      const { cleared, touchedObserved } = reconcileObservedSlots();
      if (cleared || touchedObserved) setComparedInputs(null);
      const staleNote = cleared ? ' Earlier server-observed selections were cleared.' : '';
      const apiError = error as ApiError;
      if (apiError.code === 'not_indexed') {
        setObservedStatus(
          `The vault index is not ready, so recorded writers are unavailable right now. Retry shortly or paste read-only status replies below.${staleNote}`,
        );
      } else {
        setObservedStatus(staleNote.trim());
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
    const setSlot = target === 'first' ? setFirstSlot : setSecondSlot;
    if (!key) {
      setSlot(EMPTY_SLOT);
      setComparedInputs(null);
      return;
    }
    const match = observed?.find((item) => item.key === key);
    if (!match) return;
    setSlot(slotFromOption(match));
    setComparedInputs(null);
  }

  // The only way from a recorded writer to a pasted reply: the slot is emptied first, so no
  // text of a server-observed record is ever relabelled as a self-reported paste.
  function replaceObserved(target: 'first' | 'second') {
    replacedRef.current = target;
    (target === 'first' ? setFirstSlot : setSecondSlot)(EMPTY_SLOT);
    setComparedInputs(null);
  }

  function handleSlotChange(target: 'first' | 'second', value: string) {
    // A recorded writer is shown read-only. An edit of its text, down to one space, would
    // otherwise turn the same record into a second, self-reported observation.
    if (slotsRef.current[target].source === 'observed') return;
    const setSlot = target === 'first' ? setFirstSlot : setSecondSlot;
    setComparedInputs(null);
    if (looksLikeCredential(value)) {
      setSlot({
        ...EMPTY_SLOT,
        rejectedCredential: true,
      });
      return;
    }
    setSlot({
      text: value,
      source: 'report',
      sourceDetail: 'Self-reported paste',
      observedKey: '',
      identityKey: '',
      rejectedCredential: false,
    });
  }

  function parseSlot(slot: SlotState): ParsedObservation {
    if (slot.rejectedCredential && !slot.text.trim()) {
      return credentialRejectedObservation();
    }
    return parseCallerObservation(
      slot.text,
      slot.source,
      slot.sourceDetail,
      slot.source === 'observed' ? slot.observedKey : undefined,
      slot.source === 'observed' ? slot.identityKey : undefined,
    );
  }

  function runComparison() {
    if (loadingObserved && (first.source === 'observed' || second.source === 'observed')) {
      return;
    }
    setComparedInputs({ first: parseSlot(first), second: parseSlot(second) });
  }

  const compareDisabled =
    loadingObserved && (first.source === 'observed' || second.source === 'observed');
  // Derive comparison from current session mode and shared-check availability so
  // changing registration state immediately refreshes guidance without stale links.
  const compared = comparedInputs
    ? compareIdentities(comparedInputs.first, comparedInputs.second, {
        hasSharedCheck,
        sessionMode: mode,
      })
    : null;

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
          Optional: load recorded assistant authors from the latest activity page (up to 50 writes)
          in vaults you can read on this server.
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
        <div className="space-y-1">
          <label className="block">
            First assistant’s identity report
            <textarea
              ref={firstFieldRef}
              className={FIELD}
              rows={4}
              value={first.text}
              readOnly={first.source === 'observed'}
              aria-describedby={first.source === 'observed' ? 'identity-first-observed' : undefined}
              onChange={(event) => {
                handleSlotChange('first', event.target.value);
              }}
            />
          </label>
          {first.source === 'observed' ? (
            <ObservedNote
              id="identity-first-observed"
              button="Paste a reply for the first assistant instead"
              onReplace={() => {
                replaceObserved('first');
              }}
            />
          ) : null}
          {first.rejectedCredential ? (
            <p role="status" className="text-sm text-warning">
              Looks like a credential or bearer token. Setup never asks for credentials; the value
              was cleared and not kept.
            </p>
          ) : null}
        </div>
        <div className="space-y-1">
          <label className="block">
            Second assistant’s identity report
            <textarea
              ref={secondFieldRef}
              className={FIELD}
              rows={4}
              value={second.text}
              readOnly={second.source === 'observed'}
              aria-describedby={
                second.source === 'observed' ? 'identity-second-observed' : undefined
              }
              onChange={(event) => {
                handleSlotChange('second', event.target.value);
              }}
            />
          </label>
          {second.source === 'observed' ? (
            <ObservedNote
              id="identity-second-observed"
              button="Paste a reply for the second assistant instead"
              onReplace={() => {
                replaceObserved('second');
              }}
            />
          ) : null}
          {second.rejectedCredential ? (
            <p role="status" className="text-sm text-warning">
              Looks like a credential or bearer token. Setup never asks for credentials; the value
              was cleared and not kept.
            </p>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" aria-disabled={compareDisabled} onClick={runComparison}>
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
