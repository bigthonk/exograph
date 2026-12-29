// Evidence-backed decision review panel for a captured revision case (cases-v1).
//
// Embedded inside CorrectionImpact when an authorized revision case is matched
// (or opened directly via ?event=<id>). Keeps personal browser inspection progress
// (impactProgress) and presentation/shown tracking (caseSession) strictly separate
// from service-backed verdicts (GET/POST /api/cases/review(s)).
//
// Key invariants:
// - Viewing, inspecting or skipping NEVER submits a verdict.
// - No automatic graph edits (never calls note_append or triage write routes).
// - Other reviewers' verdicts and agent-reported verdicts stay hidden for each
//   candidate until THIS reviewer submits their own judgment.
// - Assigned presentation order is preserved across interruptions; which candidates
//   were actually shown is recorded separately from verdicts.
// - Explicit evidence reference and explicit confirmation before saving, with
//   idempotent request_id preservation on transient failure retries.

import { Fragment, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';

import {
  isCaseChecksum,
  isCaseHandle,
  newReviewRequestId,
  type CaseCandidateProjection,
  type CaseDetailPage,
  type CaseEvidenceRef,
  type CaseLineRevision,
  type CaseListIncompleteReason,
  type CaseReview,
  type CaseReviewRequest,
  type CaseVerdict,
} from '../api/cases';
import { ApiError } from '../api/client';
import type { ReadResult } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { useKeyboard } from '../keyboard/context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { inspectHref } from '../provenance';
import {
  candidateDependentKey,
  caseGapMessages,
  checkRevisionFreshness,
  evidenceOptionsForCandidate,
  formatHopKind,
  formatProvenanceLabel,
  formatRevisionLabel,
  formatValidInterval,
  shortId,
  summarizeCandidateReviews,
  type CandidateReviewSummary,
  type EvidenceOption,
  type RevisionFreshness,
} from './caseReview';
import { applyPresentationOrder, useCaseSession } from './caseSession';
import {
  dependentStatus,
  summarizeProgress,
  useImpactProgress,
  type DependentStatus,
} from './impactProgress';

const LINK = 'font-medium text-accent underline underline-offset-2';
const BADGE =
  'inline-flex min-h-6 items-center rounded-sm border px-2 py-1 text-xs tracking-wide uppercase';

const VERDICT_LABEL: Record<CaseVerdict, string> = {
  revise: 'Revise',
  retain: 'Retain',
  uncertain: 'Uncertain',
};

const VERDICT_TONE: Record<CaseVerdict, string> = {
  revise: 'border-warning bg-warning-soft text-warning',
  retain: 'border-success bg-success-soft text-success',
  uncertain: 'border-accent bg-accent-soft text-accent-soft-fg',
};

const INSPECTION_BADGE: Record<DependentStatus, { label: string; tone: string }> = {
  inspected: { label: 'Inspected', tone: 'border-success bg-success-soft text-success' },
  reopened: { label: 'Reopened · changed', tone: 'border-warning bg-warning-soft text-warning' },
  pending: { label: 'Not inspected', tone: 'border-line bg-surface-2 text-fg-muted' },
};

const PAGE_LIMIT = 50;

function revisionInspectHref(rev: {
  vault: string;
  note: string;
  line_id?: string | null;
}): string {
  return inspectHref({
    vault: rev.vault,
    note: rev.note,
    ...(rev.line_id ? { line: rev.line_id } : {}),
  });
}

function candidateAccessibleName(rev: CaseLineRevision): string {
  if (rev.line_id) return `${rev.note}, line ${rev.line_id}`;
  return `${rev.note}, line ${String(rev.line)}`;
}

type EvidenceMode = 'option' | 'note' | 'manual_handle';

interface SubmitFailure {
  code: string;
  message: string;
  retryable: boolean;
  retryAfter?: number;
}

function JudgmentEditor({
  detail,
  projection,
  summary,
  freshness,
  disabledReason,
  onSaved,
  onConflict,
  onAccessLost,
  onExpired,
  onClose,
}: {
  detail: CaseDetailPage;
  projection: CaseCandidateProjection;
  summary: CandidateReviewSummary;
  freshness: RevisionFreshness;
  disabledReason: string | null;
  onSaved: (review: CaseReview) => void;
  onConflict: (note: string) => Promise<void>;
  onAccessLost: () => void;
  onExpired: () => void;
  onClose: () => void;
}) {
  const api = useApi();
  const baseId = useId();
  const rev = projection.candidate.revision;
  const options = useMemo(
    () => evidenceOptionsForCandidate(detail, projection),
    [detail, projection],
  );
  const myCurrent = summary.myCurrent;

  const [verdict, setVerdict] = useState<CaseVerdict | null>(null);
  const [evidenceMode, setEvidenceMode] = useState<EvidenceMode>('option');
  const [selectedHandle, setSelectedHandle] = useState('');
  const [notePath, setNotePath] = useState('');
  const [noteChecksum, setNoteChecksum] = useState('');
  const [lookupBusy, setLookupBusy] = useState(false);
  const [lookupError, setLookupError] = useState<string | null>(null);
  const [manualHandle, setManualHandle] = useState('');
  const [verifiesId, setVerifiesId] = useState('');
  const [stage, setStage] = useState<'draft' | 'confirm'>('draft');
  const [confirmedAmendsId, setConfirmedAmendsId] = useState<string | undefined>(undefined);
  const [requestId, setRequestId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [failure, setFailure] = useState<SubmitFailure | null>(null);

  const firstRadioRef = useRef<HTMLInputElement>(null);
  const confirmButtonRef = useRef<HTMLButtonElement>(null);
  const alertRef = useRef<HTMLDivElement>(null);

  // If the reviewer's latest judgment changed in the background while confirming,
  // never allow submitting against the superseded amends target.
  const effectiveStage =
    stage === 'confirm' && confirmedAmendsId === myCurrent?.id ? 'confirm' : 'draft';

  useEffect(() => {
    firstRadioRef.current?.focus();
  }, []);

  useEffect(() => {
    if (effectiveStage === 'confirm') {
      confirmButtonRef.current?.focus();
    }
  }, [effectiveStage]);

  useEffect(() => {
    if (failure) {
      alertRef.current?.focus();
    }
  }, [failure]);

  // Reset confirmation and idempotency key whenever the reviewer edits the draft
  // or the underlying amendment target changes.
  const invalidateRequest = useCallback(() => {
    setRequestId(null);
    setFailure(null);
    setConfirmedAmendsId(undefined);
    if (stage === 'confirm') setStage('draft');
  }, [stage]);

  const evidenceRef = useMemo<CaseEvidenceRef | null>(() => {
    if (evidenceMode === 'option') {
      return isCaseHandle(selectedHandle) ? selectedHandle : null;
    }
    if (evidenceMode === 'manual_handle') {
      const trimmed = manualHandle.trim().toLowerCase();
      return isCaseHandle(trimmed) ? trimmed : null;
    }
    const cleanNote = notePath.trim();
    const cleanChecksum = noteChecksum.trim().toLowerCase();
    if (!cleanNote || !isCaseChecksum(cleanChecksum)) return null;
    return {
      project: detail.case.project,
      vault: detail.case.scope,
      note: cleanNote,
      checksum: cleanChecksum,
    };
  }, [
    detail.case.project,
    detail.case.scope,
    evidenceMode,
    manualHandle,
    noteChecksum,
    notePath,
    selectedHandle,
  ]);

  const matchingVerifiable = useMemo(() => {
    if (!verdict || !evidenceRef) return [];
    const targetHandle = typeof evidenceRef === 'string' ? evidenceRef : null;
    return summary.verifiableReviews.filter((r) => {
      if (r.verdict !== verdict) return false;
      if (targetHandle) return r.evidence.handle === targetHandle;
      return (
        typeof evidenceRef !== 'string' &&
        r.evidence.kind === 'note' &&
        r.evidence.vault === evidenceRef.vault &&
        r.evidence.note === evidenceRef.note &&
        r.evidence.checksum === evidenceRef.checksum
      );
    });
  }, [evidenceRef, summary.verifiableReviews, verdict]);

  const activeVerifies =
    verifiesId && matchingVerifiable.some((r) => r.id === verifiesId) ? verifiesId : undefined;

  const evidenceSummary = useMemo(() => {
    if (!evidenceRef) return '';
    if (typeof evidenceRef === 'string') {
      const found = options.find((o) => o.handle === evidenceRef);
      return found
        ? `${found.role}: ${formatRevisionLabel(found.revision)}`
        : `Handle ${shortId(evidenceRef, 16)}`;
    }
    return `${evidenceRef.vault}/${evidenceRef.note} (${shortId(evidenceRef.checksum, 12)})`;
  }, [evidenceRef, options]);

  const validationReason = useMemo(() => {
    if (disabledReason) return disabledReason;
    if (!verdict) return 'Choose a verdict (Revise, Retain or Uncertain).';
    if (!evidenceRef) {
      if (evidenceMode === 'note') {
        return 'Provide both a vault-relative note path and a valid sha256 checksum.';
      }
      if (evidenceMode === 'manual_handle') {
        return 'Enter a 64-character lowercase hex evidence handle.';
      }
      return 'Choose an explicit evidence reference.';
    }
    return null;
  }, [disabledReason, evidenceMode, evidenceRef, verdict]);

  const lookupNoteRevision = async () => {
    const clean = notePath.trim();
    if (!clean || lookupBusy) return;
    setLookupBusy(true);
    setLookupError(null);
    try {
      const result = await api.call('read', { vault: detail.case.scope, note: clean });
      if (!('note' in result.loc) || !isCaseChecksum(result.loc.checksum)) {
        setLookupError('That target did not return a note checksum.');
        return;
      }
      setNoteChecksum(result.loc.checksum);
      invalidateRequest();
    } catch (err) {
      if (err instanceof ApiError) {
        setLookupError(
          err.code === 'not_found'
            ? `No readable note "${clean}" in ${detail.case.scope}.`
            : err.message,
        );
      } else {
        setLookupError('Could not look up that note revision.');
      }
    } finally {
      setLookupBusy(false);
    }
  };

  const enterConfirm = () => {
    if (validationReason) return;
    setFailure(null);
    const sameBase = confirmedAmendsId === myCurrent?.id;
    setRequestId((prev) => (sameBase && prev ? prev : newReviewRequestId()));
    setConfirmedAmendsId(myCurrent?.id);
    setStage('confirm');
  };

  const submit = async () => {
    if (!api.cases || !verdict || !evidenceRef || submitting || disabledReason) return;
    const key = requestId ?? newReviewRequestId();
    if (!requestId) setRequestId(key);
    setSubmitting(true);
    setFailure(null);

    const payload: CaseReviewRequest = {
      event: detail.case.event,
      candidate: rev.handle,
      verdict,
      evidence: evidenceRef,
      request_id: key,
      ...(myCurrent ? { amends: myCurrent.id } : {}),
      ...(activeVerifies ? { verifies: activeVerifies } : {}),
    };

    try {
      const saved = await api.cases.submitReview(payload);
      onSaved(saved);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === 'case_expired') {
          onExpired();
          return;
        }
        if (err.code === 'not_found') {
          setFailure({
            code: err.code,
            message:
              'Submission refused: your review permission may have been revoked, or the case or evidence is outside this capture.',
            retryable: false,
          });
          onAccessLost();
          return;
        }
        if (err.code === 'review_conflict') {
          // Never silently retarget or overwrite: reload history and note state,
          // and reset the request key so any new attempt requires fresh confirmation.
          setRequestId(null);
          setStage('draft');
          await onConflict(rev.note);
          setFailure({
            code: err.code,
            message:
              'Conflict (409): this candidate changed since capture, or your latest judgment changed elsewhere. Review the updated state below before deciding again.',
            retryable: false,
          });
          return;
        }
        const retryable =
          err.code === 'network' ||
          err.code === 'case_unavailable' ||
          err.code === 'internal' ||
          err.status === 429 ||
          err.status === 503;
        setFailure({
          code: err.code,
          message:
            err.code === 'network'
              ? 'Could not reach the server. Your request ID is preserved so retrying will not create a duplicate judgment.'
              : err.message,
          retryable,
          ...(err.retryAfter !== undefined ? { retryAfter: err.retryAfter } : {}),
        });
      } else {
        setFailure({
          code: 'internal',
          message: 'Unexpected error while saving judgment. Retry uses the same request ID.',
          retryable: true,
        });
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="mt-3 flex flex-col gap-3 rounded-md border border-line-control bg-surface-2 p-3 text-sm"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold text-fg">
          {myCurrent
            ? `Amend judgment (amends ${shortId(myCurrent.id, 8)})`
            : 'Record explicit judgment'}
        </p>
        <Button variant="ghost" onClick={onClose} disabled={submitting}>
          Cancel
        </Button>
      </div>

      {freshness.status === 'stale' ? (
        <p
          role="status"
          className="rounded-sm border border-warning bg-warning-soft px-3 py-2 text-warning"
        >
          This candidate note changed since the correction was captured (pinned{' '}
          <span className="font-mono">{shortId(rev.checksum, 8)}</span>, current{' '}
          <span className="font-mono">{shortId(freshness.currentChecksum ?? '', 8)}</span>). The
          server rejects new judgments on stale candidates with a conflict.
        </p>
      ) : null}

      {failure ? (
        <div
          ref={alertRef}
          tabIndex={-1}
          role="alert"
          className="flex flex-col gap-2 rounded-sm border border-danger bg-danger-soft p-3 text-danger"
        >
          <p>{failure.message}</p>
          {failure.retryAfter !== undefined ? (
            <p className="text-xs">
              Server asked to wait {String(failure.retryAfter)}s before retrying.
            </p>
          ) : null}
          {failure.retryable ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" onClick={() => void submit()} disabled={submitting}>
                {submitting ? 'Retrying…' : 'Retry submission'}
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  setStage('draft');
                  setFailure(null);
                }}
                disabled={submitting}
              >
                Edit draft
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {effectiveStage === 'draft' ? (
        <>
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 font-medium text-fg">Verdict</legend>
            <div className="flex flex-wrap gap-2">
              {(['revise', 'retain', 'uncertain'] as const).map((choice, index) => {
                const inputId = `${baseId}-verdict-${choice}`;
                const checked = verdict === choice;
                return (
                  <label
                    key={choice}
                    htmlFor={inputId}
                    className={`inline-flex min-h-9 cursor-pointer items-center gap-2 rounded-md border px-3 text-sm font-medium ${
                      checked
                        ? 'border-accent bg-accent-soft text-accent-soft-fg'
                        : 'border-line-control bg-surface text-fg hover:bg-surface-3'
                    }`}
                  >
                    <input
                      ref={index === 0 ? firstRadioRef : undefined}
                      id={inputId}
                      type="radio"
                      name={`${baseId}-verdict`}
                      value={choice}
                      checked={checked}
                      onChange={() => {
                        setVerdict(choice);
                        invalidateRequest();
                      }}
                    />
                    {VERDICT_LABEL[choice]}
                  </label>
                );
              })}
            </div>
          </fieldset>

          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 font-medium text-fg">Evidence reference</legend>
            <p className="text-xs text-fg-muted">
              Only the reference (handle or pinned note checksum) is recorded — never note body
              text.
            </p>
            <div className="flex flex-col gap-2">
              {options.map((option: EvidenceOption) => {
                const inputId = `${baseId}-ev-${option.handle}`;
                const checked = evidenceMode === 'option' && selectedHandle === option.handle;
                return (
                  <label
                    key={option.handle}
                    htmlFor={inputId}
                    className={`flex cursor-pointer items-start gap-2 rounded-md border p-2 ${
                      checked
                        ? 'border-accent bg-accent-soft text-accent-soft-fg'
                        : 'border-line bg-surface text-fg hover:bg-surface-3'
                    }`}
                  >
                    <input
                      id={inputId}
                      type="radio"
                      name={`${baseId}-evidence`}
                      className="mt-1 shrink-0"
                      checked={checked}
                      onChange={() => {
                        setEvidenceMode('option');
                        setSelectedHandle(option.handle);
                        invalidateRequest();
                      }}
                    />
                    <span className="min-w-0 wrap-anywhere">
                      <span className="font-medium">{option.role}</span>
                      {' — '}
                      <span className="font-mono text-xs">
                        {formatRevisionLabel(option.revision)}
                      </span>
                    </span>
                  </label>
                );
              })}

              <label
                htmlFor={`${baseId}-ev-note`}
                className={`flex cursor-pointer items-start gap-2 rounded-md border p-2 ${
                  evidenceMode === 'note'
                    ? 'border-accent bg-accent-soft text-accent-soft-fg'
                    : 'border-line bg-surface text-fg hover:bg-surface-3'
                }`}
              >
                <input
                  id={`${baseId}-ev-note`}
                  type="radio"
                  name={`${baseId}-evidence`}
                  className="mt-1 shrink-0"
                  checked={evidenceMode === 'note'}
                  onChange={() => {
                    setEvidenceMode('note');
                    invalidateRequest();
                  }}
                />
                <span className="min-w-0">
                  <span className="font-medium">
                    Another pre-change note in {detail.case.scope}
                  </span>
                  <span className="block text-xs text-fg-muted">
                    Use for an unlinked or cited source note (for example, sources/plan.md).
                  </span>
                </span>
              </label>

              {evidenceMode === 'note' ? (
                <div className="ml-6 flex flex-col gap-2 rounded-md border border-line bg-surface p-3">
                  <div className="flex flex-col gap-1">
                    <label htmlFor={`${baseId}-note-path`} className="text-xs font-medium text-fg">
                      Note path in {detail.case.scope}
                    </label>
                    <div className="flex flex-wrap gap-2">
                      <input
                        id={`${baseId}-note-path`}
                        type="text"
                        value={notePath}
                        onChange={(e) => {
                          setNotePath(e.target.value);
                          setLookupError(null);
                          invalidateRequest();
                        }}
                        placeholder="sources/plan.md"
                        className="min-w-0 flex-1 rounded-md border border-line-control bg-surface px-3 py-2 text-sm text-fg"
                      />
                      <Button
                        variant="secondary"
                        onClick={() => void lookupNoteRevision()}
                        disabled={!notePath.trim() || lookupBusy}
                      >
                        {lookupBusy ? 'Looking up…' : 'Look up revision'}
                      </Button>
                    </div>
                  </div>
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor={`${baseId}-note-checksum`}
                      className="text-xs font-medium text-fg"
                    >
                      Note checksum (sha256:…)
                    </label>
                    <input
                      id={`${baseId}-note-checksum`}
                      type="text"
                      value={noteChecksum}
                      onChange={(e) => {
                        setNoteChecksum(e.target.value);
                        invalidateRequest();
                      }}
                      placeholder="sha256:..."
                      className="w-full rounded-md border border-line-control bg-surface px-3 py-2 font-mono text-xs text-fg"
                    />
                  </div>
                  {lookupError ? (
                    <p role="alert" className="text-xs text-danger">
                      {lookupError}
                    </p>
                  ) : null}
                </div>
              ) : null}

              <label
                htmlFor={`${baseId}-ev-manual`}
                className={`flex cursor-pointer items-start gap-2 rounded-md border p-2 ${
                  evidenceMode === 'manual_handle'
                    ? 'border-accent bg-accent-soft text-accent-soft-fg'
                    : 'border-line bg-surface text-fg hover:bg-surface-3'
                }`}
              >
                <input
                  id={`${baseId}-ev-manual`}
                  type="radio"
                  name={`${baseId}-evidence`}
                  className="mt-1 shrink-0"
                  checked={evidenceMode === 'manual_handle'}
                  onChange={() => {
                    setEvidenceMode('manual_handle');
                    invalidateRequest();
                  }}
                />
                <span className="min-w-0">
                  <span className="font-medium">Direct captured evidence handle</span>
                </span>
              </label>

              {evidenceMode === 'manual_handle' ? (
                <div className="ml-6 flex flex-col gap-1 rounded-md border border-line bg-surface p-3">
                  <label htmlFor={`${baseId}-handle-input`} className="text-xs font-medium text-fg">
                    64-character hex handle
                  </label>
                  <input
                    id={`${baseId}-handle-input`}
                    type="text"
                    value={manualHandle}
                    onChange={(e) => {
                      setManualHandle(e.target.value);
                      invalidateRequest();
                    }}
                    placeholder="64 lowercase hex characters"
                    className="w-full rounded-md border border-line-control bg-surface px-3 py-2 font-mono text-xs text-fg"
                  />
                </div>
              ) : null}
            </div>
          </fieldset>

          {summary.revealed && matchingVerifiable.length > 0 ? (
            <div className="flex flex-col gap-1 rounded-md border border-line bg-surface p-3">
              <label htmlFor={`${baseId}-verifies`} className="text-xs font-medium text-fg">
                Optional independent verification
              </label>
              <select
                id={`${baseId}-verifies`}
                value={verifiesId}
                onChange={(e) => {
                  setVerifiesId(e.target.value);
                  invalidateRequest();
                }}
                className="w-full rounded-md border border-line-control bg-surface px-3 py-2 text-sm text-fg"
              >
                <option value="">Record standalone human judgment</option>
                {matchingVerifiable.map((r) => (
                  <option key={r.id} value={r.id}>
                    Independently verify {r.reviewer} ({shortId(r.id, 8)})
                  </option>
                ))}
              </select>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button
              variant="primary"
              aria-disabled={validationReason !== null || undefined}
              aria-describedby={validationReason ? `${baseId}-reason` : undefined}
              onClick={enterConfirm}
            >
              Review and confirm
            </Button>
            {validationReason ? (
              <span id={`${baseId}-reason`} className="text-xs text-fg-muted">
                {validationReason}
              </span>
            ) : null}
          </div>
        </>
      ) : (
        <div className="flex flex-col gap-3 rounded-md border border-accent bg-surface p-3">
          <p className="font-semibold text-fg">Confirm judgment before saving</p>
          <dl className="grid gap-2 text-sm sm:grid-cols-[auto_1fr] sm:gap-x-4">
            <dt className="text-fg-muted">Action</dt>
            <dd className="text-fg">
              {myCurrent
                ? `Amend your prior ${VERDICT_LABEL[myCurrent.verdict]} judgment (${shortId(myCurrent.id, 8)}) — prior history stays intact`
                : 'Record new judgment'}
            </dd>
            <dt className="text-fg-muted">Candidate</dt>
            <dd className="font-mono text-xs wrap-anywhere text-fg">{formatRevisionLabel(rev)}</dd>
            <dt className="text-fg-muted">Verdict</dt>
            <dd className="font-semibold text-fg">{verdict ? VERDICT_LABEL[verdict] : ''}</dd>
            <dt className="text-fg-muted">Evidence</dt>
            <dd className="font-mono text-xs wrap-anywhere text-fg">{evidenceSummary}</dd>
            {activeVerifies ? (
              <>
                <dt className="text-fg-muted">Corroborates</dt>
                <dd className="font-mono text-xs text-fg">{shortId(activeVerifies, 12)}</dd>
              </>
            ) : null}
          </dl>
          <p className="text-xs text-fg-muted">
            Saves only your attributed judgment to the review log. No graph notes or decisions will
            be edited.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              ref={confirmButtonRef}
              variant="primary"
              onClick={() => void submit()}
              disabled={submitting || disabledReason !== null}
            >
              {submitting ? 'Saving judgment…' : 'Confirm and save judgment'}
            </Button>
            <Button
              variant="secondary"
              onClick={() => {
                setStage('draft');
                setFailure(null);
              }}
              disabled={submitting}
            >
              Edit draft
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function CandidateCard({
  detail,
  projection,
  position,
  totalLoaded,
  summary,
  freshness,
  inspectionStatus,
  skipped,
  editorOpen,
  submitDisabledReason,
  onToggleInspected,
  onToggleSkipped,
  onOpenEditor,
  onCloseEditor,
  onSaved,
  onConflict,
  onAccessLost,
  onExpired,
  cardRef,
  actionButtonRef,
  verdictStatusRef,
}: {
  detail: CaseDetailPage;
  projection: CaseCandidateProjection;
  position: number;
  totalLoaded: number;
  summary: CandidateReviewSummary;
  freshness: RevisionFreshness;
  inspectionStatus: DependentStatus;
  skipped: boolean;
  editorOpen: boolean;
  submitDisabledReason: string | null;
  onToggleInspected: (checked: boolean) => void;
  onToggleSkipped: (nextSkipped: boolean) => void;
  onOpenEditor: () => void;
  onCloseEditor: () => void;
  onSaved: (review: CaseReview) => void;
  onConflict: (note: string) => Promise<void>;
  onAccessLost: () => void;
  onExpired: () => void;
  cardRef: (el: HTMLLIElement | null) => void;
  actionButtonRef: (el: HTMLButtonElement | null) => void;
  verdictStatusRef: (el: HTMLDivElement | null) => void;
}) {
  const rev = projection.candidate.revision;
  const label = candidateAccessibleName(rev);
  const validText = formatValidInterval(projection.candidate.valid);
  const inspectBadge = INSPECTION_BADGE[inspectionStatus];

  return (
    <li
      ref={cardRef}
      tabIndex={-1}
      data-case-candidate={rev.handle}
      className="rounded-md border border-line bg-surface p-3 wrap-anywhere"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
          <span className="text-xs font-medium text-fg-subtle tabular-nums">
            #{String(position + 1)} of {String(totalLoaded)}
          </span>
          <Link className={LINK} to={revisionInspectHref(rev)}>
            {rev.note}
          </Link>
          <span className="font-mono text-xs text-fg-muted">
            line {String(rev.line)}
            {rev.line_id ? ` · #^${rev.line_id}` : ''} · {shortId(rev.checksum, 8)}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {freshness.status === 'stale' ? (
            <span className={`${BADGE} border-warning bg-warning-soft text-warning`}>
              Stale candidate · note changed
            </span>
          ) : null}
          <span className={`${BADGE} ${inspectBadge.tone}`}>{inspectBadge.label}</span>
          {summary.myCurrent ? (
            <span className={`${BADGE} ${VERDICT_TONE[summary.myCurrent.verdict]}`}>
              Verdict: {VERDICT_LABEL[summary.myCurrent.verdict]}
            </span>
          ) : (
            <span className={`${BADGE} border-line bg-surface-2 text-fg-muted`}>Unreviewed</span>
          )}
          {!summary.myCurrent && skipped ? (
            <span className={`${BADGE} border-line-control bg-surface-2 text-fg-muted`}>
              Skipped
            </span>
          ) : null}
          {summary.hasConflict ? (
            <span className={`${BADGE} border-danger bg-danger-soft text-danger`}>
              Conflicting judgments
            </span>
          ) : null}
        </div>
      </div>

      <div className="mt-2">
        {freshness.status === 'fresh' && freshness.lineText ? (
          <p className="text-fg">{freshness.lineText}</p>
        ) : freshness.status === 'stale' ? (
          <p className="text-sm text-warning">
            This note has changed since capture (pinned{' '}
            <span className="font-mono text-xs">{shortId(rev.checksum, 12)}</span>). Pre-change line
            text is withheld rather than substituting the newer file.
          </p>
        ) : (
          <p className="text-sm text-fg-muted">
            Pinned decision revision{' '}
            <span className="font-mono text-xs">{shortId(rev.checksum, 12)}</span> (open in
            Inspector to read the note).
          </p>
        )}
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-fg-muted">
          <span>Reason: {projection.candidate.reason}</span>
          {projection.candidate.observed ? (
            <span>Observed {projection.candidate.observed}</span>
          ) : null}
          {validText ? <span>{validText}</span> : null}
        </p>
      </div>

      <div className="mt-2 rounded-sm bg-surface-2 px-3 py-2 text-sm">
        <p className="text-xs font-medium tracking-wide text-fg-muted uppercase">
          Authorized evidence paths ({String(projection.paths.length)})
        </p>
        {projection.paths.length > 0 ? (
          <ul className="mt-1 flex flex-col gap-1">
            {projection.paths.map((path, pathIdx) => (
              <li key={pathIdx} className="text-sm text-fg-muted">
                {path.map((hop, hopIdx) => (
                  <Fragment
                    key={`${hop.from.handle}-${hop.kind}-${hop.to.handle}-${String(hopIdx)}`}
                  >
                    {hopIdx === 0 ? (
                      <>
                        <Link className={LINK} to={revisionInspectHref(hop.from)}>
                          {hop.from.note}
                        </Link>
                        <span className="font-mono text-xs"> (L{String(hop.from.line)})</span>{' '}
                      </>
                    ) : (
                      ' → '
                    )}
                    <span className="font-medium text-fg">{formatHopKind(hop.kind)}</span>{' '}
                    <Link className={LINK} to={revisionInspectHref(hop.to)}>
                      {hop.to.note}
                    </Link>
                    <span className="font-mono text-xs">
                      {hop.to.kind === 'note'
                        ? ' (whole note)'
                        : ` (L${String(hop.to.line)}${hop.to.line_id ? ` #^${hop.to.line_id}` : ''})`}
                    </span>
                  </Fragment>
                ))}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-fg-muted">
            No captured path to the corrected line (unlinked decision).
          </p>
        )}
        {projection.paths_truncated ? (
          <p role="status" className="mt-1 text-xs text-warning">
            Evidence paths for this candidate were truncated at the server path limit.
          </p>
        ) : null}
      </div>

      <div
        ref={verdictStatusRef}
        tabIndex={-1}
        className="mt-2 rounded-sm border border-line bg-surface p-3 text-sm"
      >
        {summary.revealed && summary.myCurrent ? (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <p className="text-fg">
                Your saved judgment:{' '}
                <strong className="font-semibold">
                  {VERDICT_LABEL[summary.myCurrent.verdict]}
                </strong>{' '}
                <span className="text-xs text-fg-muted">
                  ({formatProvenanceLabel(summary.myCurrent.provenance)} ·{' '}
                  {summary.myCurrent.identity_trust} · {summary.myCurrent.recorded_at})
                </span>
              </p>
              {summary.myReviews.length > 1 ? (
                <span className="text-xs text-fg-muted">
                  Amended ({String(summary.myReviews.length)} versions)
                </span>
              ) : null}
            </div>
            <p className="text-xs text-fg-muted">
              Evidence:{' '}
              <span className="font-mono">{formatRevisionLabel(summary.myCurrent.evidence)}</span>
            </p>

            {summary.otherCurrent.length > 0 ? (
              <div className="mt-1 border-t border-line pt-2">
                <p className="text-xs font-medium tracking-wide text-fg-muted uppercase">
                  Other reviewers ({String(summary.otherCurrent.length)})
                  {summary.hasConflict ? ' — Disagreement recorded' : ''}
                </p>
                <ul className="mt-1 flex flex-col gap-1">
                  {summary.otherCurrent.map((other) => (
                    <li key={other.id} className="text-xs text-fg">
                      <span className="font-medium">{other.reviewer}</span> ({other.identity_trust},{' '}
                      {formatProvenanceLabel(other.provenance)}):{' '}
                      <strong>{VERDICT_LABEL[other.verdict]}</strong> · evidence{' '}
                      <span className="font-mono">{formatRevisionLabel(other.evidence)}</span> ·{' '}
                      {other.recorded_at}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <details className="mt-1">
              <summary className="cursor-pointer text-xs font-medium text-accent">
                Judgment history ({String(summary.history.length)})
              </summary>
              <ol className="mt-2 flex flex-col gap-1 border-l-2 border-line pl-3 text-xs text-fg-muted">
                {summary.history.map((entry) => (
                  <li key={entry.id}>
                    <span className="font-medium text-fg">{VERDICT_LABEL[entry.verdict]}</span> by{' '}
                    <span className="font-medium text-fg">{entry.reviewer}</span> (
                    {entry.identity_trust}, {formatProvenanceLabel(entry.provenance)}) at{' '}
                    {entry.recorded_at} · evidence{' '}
                    <span className="font-mono">{formatRevisionLabel(entry.evidence)}</span>
                    {entry.amends ? ` · amends ${shortId(entry.amends, 8)}` : ''}
                    {entry.verifies ? ` · verifies ${shortId(entry.verifies, 8)}` : ''}
                    {summary.supersededIds.has(entry.id) ? ' · superseded' : ' · current'}
                  </li>
                ))}
              </ol>
            </details>
          </div>
        ) : (
          <p className="text-xs text-fg-muted">
            Independent review: other reviewers&apos; judgments and agent-reported verdicts stay
            hidden until you submit your own judgment.
          </p>
        )}
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            ref={actionButtonRef}
            variant={summary.myCurrent ? 'secondary' : 'primary'}
            aria-label={`${summary.myCurrent ? 'Amend judgment' : 'Record judgment'}: ${label}`}
            onClick={editorOpen ? onCloseEditor : onOpenEditor}
          >
            {editorOpen
              ? 'Close judgment form'
              : summary.myCurrent
                ? 'Amend judgment'
                : 'Record judgment'}
          </Button>
          {!summary.myCurrent ? (
            <Button
              variant="ghost"
              aria-label={`${skipped ? 'Unskip' : 'Skip'}: ${label}`}
              onClick={() => onToggleSkipped(!skipped)}
            >
              {skipped ? 'Unskip' : 'Skip'}
            </Button>
          ) : null}
        </div>
        <Button
          variant={inspectionStatus === 'inspected' ? 'ghost' : 'secondary'}
          data-dependent-toggle={candidateDependentKey(rev)}
          aria-label={`${inspectionStatus === 'inspected' ? 'Mark unresolved' : 'Mark inspected'}: ${label}`}
          onClick={() => onToggleInspected(inspectionStatus !== 'inspected')}
        >
          {inspectionStatus === 'inspected' ? 'Mark unresolved' : 'Mark inspected'}
        </Button>
      </div>

      {editorOpen ? (
        <JudgmentEditor
          detail={detail}
          projection={projection}
          summary={summary}
          freshness={freshness}
          disabledReason={submitDisabledReason}
          onSaved={onSaved}
          onConflict={onConflict}
          onAccessLost={onAccessLost}
          onExpired={onExpired}
          onClose={onCloseEditor}
        />
      ) : null}
    </li>
  );
}

export function CaseDecisionReview({
  event,
  listIncomplete,
  listGap,
  onAccessLost,
}: {
  event: string;
  listIncomplete?: readonly CaseListIncompleteReason[];
  listGap?: string;
  onAccessLost?: () => void;
}) {
  const api = useApi();
  const session = useReadySession();
  const { overlayOpen } = useKeyboard();

  const [pages, setPages] = useState<CaseDetailPage[]>([]);
  const [settledGen, setSettledGen] = useState(-1);
  const [caseError, setCaseError] = useState<{
    kind: 'access' | 'expired' | 'unavailable';
    message: string;
  } | null>(null);
  const [restarted, setRestarted] = useState(false);
  const [loadingMore, setLoadingMore] = useState<AbortController | null>(null);
  const [moreFailed, setMoreFailed] = useState<string | null>(null);

  const [reviews, setReviews] = useState<CaseReview[] | null>(null);
  const [reviewsError, setReviewsError] = useState<string | null>(null);
  const [noteReads, setNoteReads] = useState<Record<string, ReadResult | null>>({});

  const [openEditorHandle, setOpenEditorHandle] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const [generation, setGeneration] = useState(0);

  const loadMoreButtonRef = useRef<HTMLButtonElement>(null);
  const cardRefs = useRef(new Map<string, HTMLLIElement | null>());
  const actionButtonRefs = useRef(new Map<string, HTMLButtonElement | null>());
  const verdictStatusRefs = useRef(new Map<string, HTMLDivElement | null>());
  const pendingVerdictFocus = useRef<string | null>(null);
  const fetchedNotesRef = useRef(new Set<string>());

  const caseLoading = api.cases !== undefined && settledGen !== generation;

  const firstPage = pages[0];
  const caseScope = useMemo(
    () =>
      firstPage
        ? {
            project: firstPage.case.project,
            scope: firstPage.case.scope,
            event: firstPage.case.event,
          }
        : null,
    [firstPage],
  );

  // Personal browser-only inspection progress (independent of service verdicts).
  const inspectionScope = useMemo(
    () =>
      firstPage
        ? {
            project: firstPage.case.scope,
            note: firstPage.before.prior.note,
            line: firstPage.before.prior.line_id ?? String(firstPage.before.prior.line),
            correction:
              firstPage.correction.revision.line_id ?? String(firstPage.correction.revision.line),
          }
        : { project: '', note: '', line: '', correction: '' },
    [firstPage],
  );
  const {
    inspected,
    kept: progressKept,
    removed: progressRemoved,
    setInspected,
    clear: clearInspected,
  } = useImpactProgress(session, inspectionScope);

  // Separate browser-local presentation order, shown-exposure tracking, and skips.
  const {
    session: caseSession,
    kept: sessionKept,
    recordOrder,
    recordShown,
    setSkipped,
    setActive,
  } = useCaseSession(session, caseScope);

  const handleFatalCaseError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError) {
        if (err.code === 'not_found') {
          setPages([]);
          setReviews(null);
          setNoteReads({});
          fetchedNotesRef.current.clear();
          setOpenEditorHandle(null);
          setCaseError({
            kind: 'access',
            message:
              'This revision case is unavailable with your current access. Your grant or vault access may have changed.',
          });
          onAccessLost?.();
          return;
        }
        if (err.code === 'case_expired') {
          setOpenEditorHandle(null);
          setCaseError({
            kind: 'expired',
            message: 'This revision case has expired and can no longer be reviewed.',
          });
          return;
        }
        setCaseError({
          kind: 'unavailable',
          message: err.message,
        });
        return;
      }
      setCaseError({
        kind: 'unavailable',
        message: 'Could not load this revision case.',
      });
    },
    [onAccessLost],
  );

  const fetchReviews = useCallback(
    async (signal?: AbortSignal) => {
      if (!api.cases) return;
      try {
        const history = await api.cases.readReviews(event, signal ? { signal } : undefined);
        if (signal?.aborted) return;
        setReviews(history.reviews);
        setReviewsError(null);
      } catch (err) {
        if (signal?.aborted) return;
        if (err instanceof ApiError && (err.code === 'not_found' || err.code === 'case_expired')) {
          handleFatalCaseError(err);
          return;
        }
        setReviews(null);
        setReviewsError(
          err instanceof ApiError
            ? `Saved verdicts could not be loaded (${err.message}). Do not assume this case is unreviewed.`
            : 'Saved verdicts could not be loaded. Do not assume this case is unreviewed.',
        );
      }
    },
    [api.cases, event, handleFatalCaseError],
  );

  // Load page 1 of the case and its ordered review history from the service.
  useEffect(() => {
    const casesApi = api.cases;
    if (!casesApi) return;
    const controller = new AbortController();
    fetchedNotesRef.current.clear();

    void (async () => {
      try {
        const page = await casesApi.readCase(
          event,
          { limit: PAGE_LIMIT },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setCaseError(null);
        setMoreFailed(null);
        setReviewsError(null);
        setPages([page]);
        setSettledGen(generation);
        await fetchReviews(controller.signal);
      } catch (err) {
        if (controller.signal.aborted) return;
        setSettledGen(generation);
        handleFatalCaseError(err);
      }
    })();

    return () => {
      controller.abort();
    };
  }, [api.cases, event, fetchReviews, generation, handleFatalCaseError]);

  useEffect(() => {
    const target = pendingVerdictFocus.current;
    if (!target || openEditorHandle !== null) return;
    pendingVerdictFocus.current = null;
    verdictStatusRefs.current.get(target)?.focus();
  }, [openEditorHandle, reviews]);

  const allLoadedItems = useMemo(() => {
    const seen = new Set<string>();
    const items: CaseCandidateProjection[] = [];
    for (const page of pages) {
      for (const item of page.items) {
        const handle = item.candidate.revision.handle;
        if (seen.has(handle)) continue;
        seen.add(handle);
        items.push(item);
      }
    }
    return items;
  }, [pages]);

  // Preserve assigned presentation order across reloads, skips and pagination.
  const orderedItems = useMemo(
    () => applyPresentationOrder(allLoadedItems, caseSession.order),
    [allLoadedItems, caseSession.order],
  );

  const orderedHandles = useMemo(
    () => orderedItems.map((item) => item.candidate.revision.handle),
    [orderedItems],
  );

  // Record assigned order and which candidates were actually shown, strictly
  // separate from verdicts and personal inspection marks.
  useEffect(() => {
    if (!caseScope || orderedHandles.length === 0) return;
    recordOrder(orderedHandles);
    recordShown(orderedHandles);
  }, [caseScope, orderedHandles, recordOrder, recordShown]);

  // Read authorized note contents to display exact pre-change text when fresh
  // and detect stale candidates when a note has changed since capture.
  const refreshNote = useCallback(
    async (vault: string, note: string, signal?: AbortSignal) => {
      if (!session.vaults.read.includes(vault)) return;
      const key = `${vault}\n${note}`;
      try {
        const result = await api.call(
          'read',
          { vault, note, verbosity: 'detailed', max_lines: 2000 },
          signal ? { signal } : undefined,
        );
        if (signal?.aborted) return;
        fetchedNotesRef.current.add(key);
        setNoteReads((prev) => ({ ...prev, [key]: result }));
      } catch {
        if (signal?.aborted) return;
        fetchedNotesRef.current.add(key);
        setNoteReads((prev) => ({ ...prev, [key]: null }));
      }
    },
    [api, session.vaults.read],
  );

  const noteTargetsKey = useMemo(() => {
    if (!firstPage) return '';
    const unique = new Set<string>([
      `${firstPage.before.prior.vault}\n${firstPage.before.prior.note}`,
      `${firstPage.correction.revision.vault}\n${firstPage.correction.revision.note}`,
      ...allLoadedItems.map(
        (item) => `${item.candidate.revision.vault}\n${item.candidate.revision.note}`,
      ),
    ]);
    return [...unique].sort().join('\0');
  }, [allLoadedItems, firstPage]);

  useEffect(() => {
    if (!noteTargetsKey) return;
    const controller = new AbortController();
    for (const key of noteTargetsKey.split('\0')) {
      if (fetchedNotesRef.current.has(key)) continue;
      const [vault = '', note = ''] = key.split('\n');
      if (!vault || !note || !session.vaults.read.includes(vault)) continue;
      void api
        .call(
          'read',
          { vault, note, verbosity: 'detailed', max_lines: 2000 },
          { signal: controller.signal },
        )
        .then(
          (result) => {
            if (controller.signal.aborted) return;
            fetchedNotesRef.current.add(key);
            setNoteReads((prev) => ({ ...prev, [key]: result }));
          },
          () => {
            if (controller.signal.aborted) return;
            fetchedNotesRef.current.add(key);
            setNoteReads((prev) => ({ ...prev, [key]: null }));
          },
        );
    }
    return () => {
      controller.abort();
    };
  }, [api, generation, noteTargetsKey, session.vaults.read]);

  // On external memory edits, refresh note freshness checks without clobbering an open draft.
  useMemoryRefresh(() => {
    if (!firstPage) return;
    const keys = [...fetchedNotesRef.current];
    for (const key of keys) {
      const [vault = '', note = ''] = key.split('\n');
      if (vault && note) void refreshNote(vault, note);
    }
  });

  useEffect(() => () => loadingMore?.abort(), [loadingMore]);

  const cancelLoadMore = useCallback(() => {
    loadingMore?.abort();
    setLoadingMore(null);
    loadMoreButtonRef.current?.focus();
  }, [loadingMore]);

  useEffect(() => {
    if (!loadingMore || overlayOpen) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.defaultPrevented || ev.key !== 'Escape') return;
      ev.preventDefault();
      cancelLoadMore();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [cancelLoadMore, loadingMore, overlayOpen]);

  const loadMore = async () => {
    const last = pages.at(-1);
    if (!api.cases || !last?.more || !last.cursor || loadingMore) return;
    const controller = new AbortController();
    setLoadingMore(controller);
    setMoreFailed(null);
    try {
      const nextPage = await api.cases.readCase(
        event,
        { cursor: last.cursor, limit: PAGE_LIMIT },
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      setPages((prev) => [...prev, nextPage]);
      setRestarted(false);
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ApiError) {
        if (err.code === 'cursor_expired') {
          setRestarted(true);
          setGeneration((g) => g + 1);
          return;
        }
        if (err.code === 'not_found' || err.code === 'case_expired') {
          handleFatalCaseError(err);
          return;
        }
        setMoreFailed(err.message);
      } else {
        setMoreFailed('Could not load the next page of candidates.');
      }
    } finally {
      if (!controller.signal.aborted) setLoadingMore(null);
    }
  };

  const recheckAccess = useCallback(() => {
    void fetchReviews();
  }, [fetchReviews]);

  if (caseLoading) {
    return <p role="status">Loading captured revision case…</p>;
  }

  if (caseError) {
    return (
      <div
        role="alert"
        className="flex flex-col gap-2 rounded-md border border-danger bg-danger-soft p-3 text-sm text-danger"
      >
        <p>{caseError.message}</p>
        {caseError.kind !== 'expired' ? (
          <div>
            <Button
              variant="secondary"
              onClick={() => {
                setRestarted(false);
                setGeneration((g) => g + 1);
              }}
            >
              Try again
            </Button>
          </div>
        ) : null}
      </div>
    );
  }

  if (!firstPage) return null;

  const gaps = caseGapMessages(pages, listIncomplete, listGap);
  const lastPage = pages.at(-1);
  const skippedSet = new Set(caseSession.skipped);
  const shownSet = new Set(caseSession.shown);

  const priorRead = noteReads[`${firstPage.before.prior.vault}\n${firstPage.before.prior.note}`];
  const corrRead =
    noteReads[`${firstPage.correction.revision.vault}\n${firstPage.correction.revision.note}`];
  // Appending the correction line moves the source note's checksum from prior.checksum
  // to correction.revision.checksum without modifying earlier lines.
  const priorFresh = checkRevisionFreshness(
    firstPage.before.prior,
    priorRead ?? undefined,
    firstPage.correction.revision.vault === firstPage.before.prior.vault &&
      firstPage.correction.revision.note === firstPage.before.prior.note
      ? firstPage.correction.revision.checksum
      : undefined,
  );
  const corrFresh = checkRevisionFreshness(firstPage.correction.revision, corrRead ?? undefined);

  const summaries = new Map<string, CandidateReviewSummary>();
  let judgedCount = 0;
  let skippedUnreviewedCount = 0;
  for (const item of orderedItems) {
    const handle = item.candidate.revision.handle;
    const summary = summarizeCandidateReviews(reviews ?? [], handle, session.caller);
    summaries.set(handle, summary);
    if (summary.myCurrent) judgedCount += 1;
    else if (skippedSet.has(handle)) skippedUnreviewedCount += 1;
  }
  const unreviewedCount = orderedItems.length - judgedCount;
  const shownLoadedCount = orderedItems.filter((item) =>
    shownSet.has(item.candidate.revision.handle),
  ).length;

  const inspectionRows = orderedItems.map((item) => ({
    key: candidateDependentKey(item.candidate.revision),
    revision: item.candidate.revision.checksum,
  }));
  const progress = summarizeProgress(inspectionRows, inspected);

  const submitDisabledReason = reviewsError
    ? 'Reload saved verdicts before submitting so existing history is not missed.'
    : reviews === null
      ? 'Waiting for saved verdicts to load.'
      : null;

  return (
    <div className="flex flex-col gap-4" data-case-event={firstPage.case.event}>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>

      <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs text-fg-muted">
        <p>
          Case <span className="font-mono">{shortId(firstPage.case.event, 12)}</span> ·{' '}
          {firstPage.case.project} / {firstPage.case.scope} · commit{' '}
          {String(firstPage.correction.commit)} (before write {String(firstPage.before.through)}) ·
          recorded {firstPage.correction.recorded_at} · expires {firstPage.case.expires_at}
        </p>
        <Button
          variant="ghost"
          onClick={() => {
            setRestarted(false);
            setGeneration((g) => g + 1);
          }}
        >
          Refresh case
        </Button>
      </div>

      {restarted ? (
        <p
          role="status"
          className="rounded-md border border-warning bg-warning-soft p-3 text-sm text-warning"
        >
          Access or case state changed while paging. Reloaded from page 1 while keeping your
          assigned candidate order.
        </p>
      ) : null}

      <div className="grid gap-3 md:grid-cols-2">
        {(
          [
            ['Original (before correction)', firstPage.before.prior, priorFresh],
            ['Correction', firstPage.correction.revision, corrFresh],
          ] as const
        ).map(([title, rev, fresh]) => (
          <div key={title} className="rounded-md border border-line bg-surface-2 p-3">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <Link className={LINK} to={revisionInspectHref(rev)}>
                {title}
              </Link>
              <span className="font-mono text-xs text-fg-muted">
                {rev.note} · line {String(rev.line)}
                {rev.line_id ? ` · #^${rev.line_id}` : ''} · {shortId(rev.checksum, 8)}
              </span>
            </div>
            <p className="mt-1 text-sm text-fg">
              {fresh.status === 'fresh' && fresh.lineText
                ? fresh.lineText
                : fresh.status === 'stale'
                  ? 'Note changed since this revision was captured (open in Inspector to compare).'
                  : 'Open in Inspector to read this pinned revision.'}
            </p>
          </div>
        ))}
      </div>

      {gaps.length > 0 ? (
        <div
          role="status"
          className="flex flex-col gap-1 rounded-md border border-warning bg-warning-soft p-3 text-sm text-warning"
        >
          <p className="font-medium">Coverage gaps and limits</p>
          <ul className="list-disc pl-5">
            {gaps.map((msg) => (
              <li key={msg}>{msg}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {reviewsError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-danger bg-danger-soft p-3 text-sm text-danger"
        >
          <p>{reviewsError}</p>
          <Button variant="secondary" onClick={() => void fetchReviews()}>
            Retry loading verdicts
          </Button>
        </div>
      ) : null}

      <div className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-col gap-1">
            <p className="text-fg">
              <strong>Saved judgments (service):</strong> {String(judgedCount)} judged ·{' '}
              {String(unreviewedCount)} unreviewed
              {skippedUnreviewedCount > 0 ? ` (${String(skippedUnreviewedCount)} skipped)` : ''}.
            </p>
            <p className="text-xs text-fg-muted">
              Shown in this review: {String(shownLoadedCount)} of {String(orderedItems.length)}{' '}
              loaded {orderedItems.length === 1 ? 'candidate' : 'candidates'}
              {lastPage?.more ? ' (unread pages remain unshown)' : ''}. Viewing, inspecting or
              skipping never submits a verdict and never edits graph decisions.
            </p>
            <p className="text-xs text-fg-muted">
              Personal inspection progress (this browser, separate from verdicts):{' '}
              {String(progress.inspected)} of {String(progress.total)} loaded inspected.
            </p>
          </div>
          {progress.savedTotal > 0 ? (
            <Button variant="ghost" onClick={() => clearInspected(inspected)}>
              Clear personal progress
            </Button>
          ) : null}
        </div>
        {!progressRemoved ? (
          <p role="alert" className="text-xs text-danger">
            Not removed. Your saved inspection checks cannot be read right now, so they stay.
          </p>
        ) : null}
        {!progressKept || !sessionKept ? (
          <p role="status" className="text-xs text-warning">
            Browser storage is unavailable. Personal inspection marks and presentation order are
            held only for this tab; service verdicts still save normally.
          </p>
        ) : null}
      </div>

      {orderedItems.length > 0 ? (
        <ol aria-label="Eligible pre-change decisions" className="flex flex-col gap-3">
          {orderedItems.map((item, idx) => {
            const rev = item.candidate.revision;
            const handle = rev.handle;
            const depKey = candidateDependentKey(rev);
            const summary = summaries.get(handle) ?? {
              myReviews: [],
              myCurrent: null,
              revealed: false,
              otherCurrent: [],
              history: [],
              hasConflict: false,
              distinctVerdicts: [],
              supersededIds: new Set<string>(),
              verifiableReviews: [],
            };
            const noteRead = noteReads[`${rev.vault}\n${rev.note}`];
            const freshness = checkRevisionFreshness(rev, noteRead ?? undefined);
            const inspStatus = dependentStatus(inspected, depKey, rev.checksum);

            return (
              <CandidateCard
                key={handle}
                detail={firstPage}
                projection={item}
                position={idx}
                totalLoaded={orderedItems.length}
                summary={summary}
                freshness={freshness}
                inspectionStatus={inspStatus}
                skipped={skippedSet.has(handle)}
                editorOpen={openEditorHandle === handle}
                submitDisabledReason={submitDisabledReason}
                cardRef={(el) => {
                  if (el) cardRefs.current.set(handle, el);
                  else cardRefs.current.delete(handle);
                }}
                actionButtonRef={(el) => {
                  if (el) actionButtonRefs.current.set(handle, el);
                  else actionButtonRefs.current.delete(handle);
                }}
                verdictStatusRef={(el) => {
                  if (el) verdictStatusRefs.current.set(handle, el);
                  else verdictStatusRefs.current.delete(handle);
                }}
                onToggleInspected={(checked) => setInspected(depKey, rev.checksum, checked)}
                onToggleSkipped={(nextSkipped) => {
                  setSkipped(handle, nextSkipped);
                  if (nextSkipped) {
                    setOpenEditorHandle((cur) => (cur === handle ? null : cur));
                    setAnnouncement(`Skipped ${candidateAccessibleName(rev)}. Still unreviewed.`);
                    const nextItem = orderedItems[idx + 1];
                    if (nextItem) {
                      const nextHandle = nextItem.candidate.revision.handle;
                      setActive(nextHandle);
                      cardRefs.current.get(nextHandle)?.focus();
                    }
                  } else {
                    setAnnouncement(`Unskipped ${candidateAccessibleName(rev)}.`);
                  }
                }}
                onOpenEditor={() => {
                  setActive(handle);
                  setOpenEditorHandle(handle);
                }}
                onCloseEditor={() => {
                  setOpenEditorHandle(null);
                  actionButtonRefs.current.get(handle)?.focus();
                }}
                onSaved={(saved) => {
                  pendingVerdictFocus.current = handle;
                  setReviews((prev) => {
                    const list = prev ?? [];
                    return list.some((r) => r.id === saved.id) ? list : [...list, saved];
                  });
                  setSkipped(handle, false);
                  setOpenEditorHandle(null);
                  setAnnouncement(
                    `Saved ${VERDICT_LABEL[saved.verdict]} judgment for ${candidateAccessibleName(rev)}.`,
                  );
                  void fetchReviews();
                }}
                onConflict={async (note) => {
                  await Promise.all([fetchReviews(), refreshNote(rev.vault, note)]);
                }}
                onAccessLost={recheckAccess}
                onExpired={() => {
                  setOpenEditorHandle(null);
                  setCaseError({
                    kind: 'expired',
                    message: 'This revision case has expired and can no longer be reviewed.',
                  });
                }}
              />
            );
          })}
        </ol>
      ) : gaps.length > 0 ? null : (
        <p className="text-sm text-fg-muted">
          No eligible pre-change decision candidates were recorded for this correction.
        </p>
      )}

      {lastPage?.more ? (
        <div className="flex flex-col gap-2">
          {moreFailed ? (
            <p role="alert" className="text-sm text-danger">
              Could not load more candidates: {moreFailed}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              ref={loadMoreButtonRef}
              onClick={loadingMore ? cancelLoadMore : () => void loadMore()}
            >
              {loadingMore ? 'Cancel' : 'Load more candidates'}
            </Button>
            {loadingMore ? (
              <span role="status" className="text-xs text-fg-muted">
                Loading more candidates… Press Escape to cancel.
              </span>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
