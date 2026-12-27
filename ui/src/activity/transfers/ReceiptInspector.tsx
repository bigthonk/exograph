import { useContext, useId, useState } from 'react';

import { SessionContext } from '../../app/session-context';
import { Button } from '../../components/Button';
import { receiverName, REPLACED } from './explain';
import {
  inspectReceipt,
  liveSourceChecksum,
  type ExpectedRevision,
  type ReceiptEvaluation,
  type ReceiptInspectionResult,
  type ReceiptVerdict,
} from './receipt';
import type { Transfer } from './types';

export interface ReceiptInspectorProps {
  transfer: Transfer;
  /** Readable vault scope when rendered outside `<SessionProvider>` or alongside a loaded report. */
  readable?: readonly string[] | undefined;
  /** Optional live note checksums when the caller holds them beyond `transfer.support`. */
  expectedRevision?: ExpectedRevision | undefined;
  /** Optional prefilled expected task name or identifier. */
  expectedTask?: string | undefined;
  /** Optional caller context key; changing it clears all local inspection state. */
  contextKey?: string | undefined;
}

const VERDICT_META: Record<ReceiptVerdict, { label: string; tone: string }> = {
  corroborated: {
    label: 'Corroborated locally · External receipt (live stage unchanged)',
    tone: 'bg-success-soft text-success',
  },
  'independent-check-only': {
    label: 'Independent check passed · No reported action in this receipt (live stage unchanged)',
    tone: 'bg-surface-2 text-fg',
  },
  'action-not-completed': {
    label: 'Unverified · Independent check passed, but actor did not report completing the action',
    tone: 'bg-warning-soft text-warning',
  },
  contradicted: {
    label: 'Contradicted · Contradictory outcome recorded (local receipt)',
    tone: 'bg-danger-soft text-danger',
  },
  negative: {
    label: 'Negative result · Independent check failed (local receipt)',
    tone: 'bg-danger-soft text-danger',
  },
  'self-attested': {
    label: 'Unverified · Self-attestation cannot corroborate this claim',
    tone: 'bg-warning-soft text-warning',
  },
  mismatch: {
    label: 'Not corroborated · Receipt does not match this visible transfer',
    tone: 'bg-danger-soft text-danger',
  },
  'unverified-missing-check': {
    label: 'Unverified · Missing independent check (not a negative result)',
    tone: 'bg-surface-2 text-fg',
  },
  'unverified-inconclusive-check': {
    label: 'Unverified · Inconclusive independent check (neither pass nor fail)',
    tone: 'bg-surface-2 text-fg',
  },
  'unverified-missing-context': {
    label: 'Unverified · Missing verification context',
    tone: 'bg-warning-soft text-warning',
  },
};

const INPUT =
  'w-full rounded-md border border-line-control bg-surface-2 px-3 py-2 text-sm text-fg placeholder:text-fg-subtle';

function EvaluatedResult({ evaluation }: { evaluation: ReceiptEvaluation }) {
  const { verdict, checks, provenance, selfReport, independentCheck, contradiction, receipt } =
    evaluation;
  const meta = VERDICT_META[verdict];

  return (
    <div
      role="region"
      aria-label="Receipt inspection result"
      className="space-y-3 rounded-md border border-line bg-surface p-3 text-sm"
    >
      <p className={`rounded-md px-3 py-2 font-semibold ${meta.tone}`}>{meta.label}</p>

      <div className="space-y-1">
        <h5 className="font-semibold text-fg">Match against visible transfer</h5>
        <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
          <dt className="font-medium text-fg-muted">Source citation</dt>
          <dd>
            {checks.sourceLocation === 'matched' && checks.sourceLine === 'matched'
              ? `Matched · ${receipt.citation.vault}/${receipt.citation.note} · ${receipt.citation.line_id}`
              : `Mismatch · receipt cites ${receipt.citation.vault}/${receipt.citation.note} · ${receipt.citation.line_id}`}
          </dd>
          <dt className="font-medium text-fg-muted">Citation revision</dt>
          <dd className="font-mono text-mono">
            {checks.sourceChecksum === 'matched'
              ? `Matched · ${receipt.citation.checksum}`
              : checks.sourceChecksum === 'missing-live-revision'
                ? `Unverified (missing live checksum) · receipt has ${receipt.citation.checksum}`
                : `Mismatch · receipt has ${receipt.citation.checksum}`}
          </dd>
          {checks.destination !== 'not-specified' && (
            <>
              <dt className="font-medium text-fg-muted">Destination citation</dt>
              <dd>
                {checks.destination === 'matched'
                  ? 'Matched'
                  : checks.destination === 'missing-live-revision'
                    ? 'Unverified (missing live destination checksum)'
                    : 'Mismatch'}
              </dd>
            </>
          )}
          <dt className="font-medium text-fg-muted">Task</dt>
          <dd>
            {checks.task === 'matched'
              ? `Matched · ${receipt.task}`
              : checks.task === 'missing-expected-task'
                ? `Unverified (no expected task entered) · receipt names "${receipt.task}"`
                : `Mismatch · receipt names "${receipt.task}"`}
          </dd>
        </dl>
        {checks.mismatches.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-danger">
            {checks.mismatches.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
        {checks.missingContext.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-warning">
            {checks.missingContext.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </div>

      <div className="space-y-1 border-t border-line pt-2">
        <h5 className="font-semibold text-fg">Receipt provenance</h5>
        <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
          <dt className="font-medium text-fg-muted">Trust</dt>
          <dd>Local import · Unverified by Exograph server (live stage and counts unchanged)</dd>
          <dt className="font-medium text-fg-muted">Reviewed by</dt>
          <dd>
            {provenance.reviewed_by}
            {provenance.selfReviewed ? ' (self-attestation: matches actor or receiver)' : ''}
          </dd>
          <dt className="font-medium text-fg-muted">Reviewed at</dt>
          <dd>{provenance.reviewed_at}</dd>
          <dt className="font-medium text-fg-muted">Origin</dt>
          <dd>{provenance.source}</dd>
          {provenance.receipt_id && (
            <>
              <dt className="font-medium text-fg-muted">Receipt ID</dt>
              <dd className="font-mono text-mono">{provenance.receipt_id}</dd>
            </>
          )}
        </dl>
      </div>

      <div className="space-y-2 border-t border-line pt-2">
        <h5 className="font-semibold text-fg">Separate evidence in this receipt</h5>
        <dl className="grid gap-x-3 gap-y-2 sm:grid-cols-[auto_1fr]">
          <dt className="font-medium text-fg-muted">Reported action (self-report)</dt>
          <dd>
            {selfReport.state === 'missing' ? (
              selfReport.message
            ) : (
              <div className="space-y-1">
                <p>
                  Self-report ({selfReport.status}) · {selfReport.actor} · {selfReport.at}
                </p>
                <p>{selfReport.summary}</p>
                <p className="text-fg-muted">
                  Unverified on its own. Self-reports do not corroborate outcomes.
                </p>
              </div>
            )}
          </dd>

          <dt className="font-medium text-fg-muted">Independent check</dt>
          <dd>
            {independentCheck.state === 'missing' ? (
              independentCheck.message
            ) : independentCheck.state === 'self-attested' ? (
              <div className="space-y-1 text-warning">
                <p>{independentCheck.message}</p>
                <p>
                  Claimed {independentCheck.claimedOutcome} by {independentCheck.checker} at{' '}
                  {independentCheck.at} · {independentCheck.criterion}
                </p>
                {independentCheck.summary && <p>{independentCheck.summary}</p>}
              </div>
            ) : (
              <div className="space-y-1">
                <p
                  className={
                    independentCheck.state === 'negative'
                      ? 'font-medium text-danger'
                      : independentCheck.state === 'passed'
                        ? 'font-medium text-success'
                        : 'text-fg'
                  }
                >
                  {independentCheck.message} · {independentCheck.criterion}
                </p>
                <p className="text-fg-muted">
                  Checked by {independentCheck.checker} at {independentCheck.at}
                </p>
                {independentCheck.summary && <p>{independentCheck.summary}</p>}
              </div>
            )}
          </dd>

          <dt className="font-medium text-fg-muted">Contradictory outcome</dt>
          <dd>
            {contradiction.state === 'none' ? (
              'None recorded'
            ) : (
              <p className="text-danger">
                Observed by {contradiction.explicit.observer} at {contradiction.explicit.at}:{' '}
                {contradiction.explicit.summary}
              </p>
            )}
          </dd>
        </dl>
      </div>
    </div>
  );
}

function InspectorBody({
  transfer,
  readable,
  expectedRevision,
  initialTask,
}: {
  transfer: Transfer;
  readable: readonly string[];
  expectedRevision?: ExpectedRevision | undefined;
  initialTask: string;
}) {
  const [open, setOpen] = useState(false);
  const [taskInput, setTaskInput] = useState(initialTask);
  const [raw, setRaw] = useState('');
  const [result, setResult] = useState<ReceiptInspectionResult | null>(null);
  const taskId = useId();
  const jsonId = useId();

  const receiver = receiverName(transfer);
  const expectedSource = liveSourceChecksum(transfer, expectedRevision);

  const onInspect = () => {
    setResult(
      inspectReceipt(raw, {
        transfer,
        readable,
        expectedTask: taskInput,
        expectedRevision,
      }),
    );
  };

  const onClear = () => {
    setRaw('');
    setResult(null);
    setTaskInput(initialTask);
  };

  return (
    <div className="space-y-2">
      <Button
        variant="secondary"
        aria-expanded={open}
        onClick={() => {
          setOpen((was) => !was);
        }}
      >
        {open ? 'Hide reviewed receipt' : 'Inspect reviewed receipt'}
        <span className="sr-only">
          {' '}
          for {transfer.source.note}, line {transfer.source.line_id}
        </span>
      </Button>

      {open && (
        <section
          aria-label="Reviewed receipt inspection"
          className="space-y-3 rounded-lg border border-line bg-bg p-3 text-sm"
        >
          <p className="text-fg-muted">
            Local inspection only. Nothing is uploaded, stored, or counted. Imported claims stay
            unverified until corroborated and never elevate a live stage.
          </p>

          <dl className="grid gap-x-3 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
            <dt className="font-medium text-fg-muted">Visible source</dt>
            <dd>
              {transfer.source.vault}/{transfer.source.note} · {transfer.source.line_id}
            </dd>
            <dt className="font-medium text-fg-muted">Expected revision</dt>
            <dd className="font-mono text-mono">
              {expectedSource
                ? expectedSource.basis === 'served-revision'
                  ? `${expectedSource.checksum} (served revision)`
                  : `${expectedSource.checksum} (current note only; no historical served revision — cannot corroborate)`
                : 'Unavailable in live records'}
            </dd>
            {transfer.destination && (
              <>
                <dt className="font-medium text-fg-muted">Visible destination</dt>
                <dd>
                  {transfer.destination.vault}/{transfer.destination.note} ·{' '}
                  {transfer.destination.line_id}
                </dd>
              </>
            )}
            <dt className="font-medium text-fg-muted">Receiver</dt>
            <dd>{receiver ?? 'Unknown receiver (corroboration unavailable)'}</dd>
          </dl>

          {transfer.source.replaced !== 'none' && (
            <p className="text-warning">{REPLACED[transfer.source.replaced].trim()}</p>
          )}

          <div className="flex flex-col gap-1">
            <label htmlFor={taskId} className="font-medium text-fg-muted">
              Expected task
            </label>
            <input
              id={taskId}
              type="text"
              className={INPUT}
              value={taskInput}
              placeholder="Rehearse the rollback with the engineer on call"
              autoComplete="off"
              onChange={(event) => {
                setTaskInput(event.target.value);
                setResult(null);
              }}
            />
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor={jsonId} className="font-medium text-fg-muted">
              Reviewed receipt JSON
            </label>
            <textarea
              id={jsonId}
              rows={6}
              spellCheck={false}
              className={`${INPUT} font-mono text-mono`}
              value={raw}
              placeholder='{"schema":"exograph-review-receipt/1", ...}'
              onChange={(event) => {
                setRaw(event.target.value);
                setResult(null);
              }}
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary" disabled={!raw.trim()} onClick={onInspect}>
              Inspect receipt
            </Button>
            <Button
              variant="ghost"
              disabled={!raw && !result && taskInput === initialTask}
              onClick={onClear}
            >
              Clear receipt
            </Button>
          </div>

          {result && result.status === 'rejected' && (
            <div
              role="alert"
              className="rounded-md border border-line bg-danger-soft p-3 text-danger"
            >
              <p className="font-semibold">Rejected · Hidden or inaccessible source reference</p>
              <p>{result.message}</p>
            </div>
          )}

          {result && result.status === 'invalid' && (
            <div
              role="status"
              className="rounded-md border border-line bg-warning-soft p-3 text-warning"
            >
              <p className="font-semibold">Not inspected · Invalid receipt JSON</p>
              <p>{result.message}</p>
              <p>Live transfer stages and counts are unchanged.</p>
            </div>
          )}

          {result && result.status === 'evaluated' && <EvaluatedResult evaluation={result} />}
        </section>
      )}
    </div>
  );
}

/**
 * Explicit local inspection of a reviewed receipt against one visible transfer.
 * Clears all local state synchronously whenever the viewer, readable scope, transfer,
 * revision, or caller context changes.
 */
export function ReceiptInspector({
  transfer,
  readable,
  expectedRevision,
  expectedTask,
  contextKey,
}: ReceiptInspectorProps) {
  const sessionCtx = useContext(SessionContext);
  let effectiveReadable: readonly string[];
  let sessionKey: string;
  if (sessionCtx) {
    if (sessionCtx.state.status === 'ready') {
      const { caller, vaults } = sessionCtx.state.session;
      effectiveReadable = readable ? readable.filter((v) => vaults.read.includes(v)) : vaults.read;
      sessionKey = JSON.stringify([caller.actor, caller.chain, vaults.read]);
    } else {
      effectiveReadable = [];
      sessionKey = sessionCtx.state.status;
    }
  } else {
    // Fail closed when rendered outside <SessionProvider> with no explicit readable scope.
    effectiveReadable = readable ?? [];
    sessionKey = 'standalone';
  }

  const scope = new Set(effectiveReadable.map((v) => v.trim()).filter((v) => v.length > 0));
  const authorized =
    scope.has(transfer.source.vault) &&
    (!transfer.destination || scope.has(transfer.destination.vault));

  if (!authorized) {
    return (
      <p
        role="alert"
        className="rounded-md border border-line bg-danger-soft p-3 text-sm text-danger"
      >
        Receipt inspection unavailable: this transfer is outside your current readable vaults.
      </p>
    );
  }

  const expectedSource = liveSourceChecksum(transfer, expectedRevision);
  const resetKey = JSON.stringify([
    sessionKey,
    effectiveReadable,
    transfer.id,
    transfer.receiver.actor,
    transfer.receiver.kind ?? null,
    transfer.source.vault,
    transfer.source.note,
    transfer.source.line_id,
    transfer.source.replaced,
    transfer.destination?.vault ?? null,
    transfer.destination?.note ?? null,
    transfer.destination?.line_id ?? null,
    expectedSource?.checksum ?? null,
    expectedRevision?.destinationChecksum ?? null,
    expectedTask ?? null,
    contextKey ?? null,
  ]);

  return (
    <InspectorBody
      key={resetKey}
      transfer={transfer}
      readable={effectiveReadable}
      expectedRevision={expectedRevision}
      initialTask={expectedTask ?? ''}
    />
  );
}
