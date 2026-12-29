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
//   actually entered the viewport (shown) is recorded separately from verdicts.
// - Explicit evidence reference and explicit confirmation before saving, freezing
//   the exact confirmed payload for idempotent request_id retries.

import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Link, useBlocker, useSearchParams } from 'react-router';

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
import type { NoteLoc, ReadResult } from '../api/generated';
import { useApi, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { useKeyboard } from '../keyboard/context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { inspectHref, inspectLineHref } from '../provenance';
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
import { applyPresentationOrder, MAX_HANDLES_PER_CASE, useCaseSession } from './caseSession';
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

// Keep the transport deadline separate from cancellation by navigation. A
// timeout is an outcome the caller must handle, even if the transport hangs.
async function bounded<T>(
  parent: AbortSignal,
  call: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const deadline = new AbortController();
  const signal = AbortSignal.any([parent, deadline.signal]);
  const timeout = new DOMException('Timed out', 'TimeoutError');
  const timer = window.setTimeout(() => deadline.abort(timeout), 30_000);
  try {
    return await Promise.race([
      call(signal),
      new Promise<never>((_, reject) => {
        signal.addEventListener(
          'abort',
          () =>
            reject(deadline.signal.aborted ? timeout : new DOMException('Cancelled', 'AbortError')),
          { once: true },
        );
      }),
    ]);
  } finally {
    window.clearTimeout(timer);
  }
}

const EMPTY_SUMMARY: CandidateReviewSummary = {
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

function replacementSearch(
  current: URLSearchParams,
  target: { vault: string; note: string; line: string; correction: string },
): string {
  const next = new URLSearchParams();
  const kind = current.get('kind');
  if (kind) next.set('kind', kind);
  next.set('vault', target.vault);
  next.set('note', target.note);
  next.set('line', target.line);
  next.set('correction', target.correction);
  return `?${next.toString()}`;
}

function uniqueReplacementLocs(locs: readonly NoteLoc[]): NoteLoc[] {
  const seen = new Set<string>();
  const out: NoteLoc[] = [];
  for (const loc of locs) {
    const key = JSON.stringify([loc.vault, loc.note, loc.line_id ?? loc.lines ?? null]);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(loc);
  }
  return out;
}

type HistoryStatus = 'loading' | 'ready' | 'error';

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
  if (rev.line_id) return `${rev.note}, line ${rev.line_id} (L${String(rev.line)})`;
  return `${rev.note}, line ${String(rev.line)}`;
}

type EvidenceMode = 'option' | 'note' | 'manual_handle';

interface SubmitFailure {
  code: string;
  message: string;
  retryable: boolean;
  retryAfter?: number;
}

interface UnconfirmedSubmission {
  payload: CaseReviewRequest;
  message: string;
  retryAfter?: number;
}

function isAmbiguousSubmissionError(err: unknown): boolean {
  if (!(err instanceof ApiError)) return true;
  return (
    err.code === 'network' ||
    err.code === 'case_unavailable' ||
    err.code === 'internal' ||
    err.status === 429 ||
    err.status === 503
  );
}

function ambiguousSubmissionMessage(err: unknown): { message: string; retryAfter?: number } {
  if (err instanceof DOMException && err.name === 'TimeoutError') {
    return {
      message:
        'We do not know whether this was saved. Retry sends the same request with the same request ID.',
    };
  }
  if (err instanceof ApiError) {
    return {
      message:
        err.code === 'network'
          ? 'Could not reach the server. Your request ID is preserved so retrying will not create a duplicate judgment.'
          : err.message,
      ...(err.retryAfter !== undefined ? { retryAfter: err.retryAfter } : {}),
    };
  }
  return {
    message: 'Unexpected error while saving judgment. Retry uses the same request ID.',
  };
}

function JudgmentEditor({
  detail,
  projection,
  summary,
  freshness,
  unconfirmed,
  submissionBusy,
  disabledReason,
  onSubmitReview,
  onConflict,
  onSubmissionNotFound,
  onExpired,
  onClose,
}: {
  detail: CaseDetailPage;
  projection: CaseCandidateProjection;
  summary: CandidateReviewSummary;
  freshness: RevisionFreshness;
  unconfirmed: UnconfirmedSubmission | null;
  submissionBusy: boolean;
  disabledReason: string | null;
  onSubmitReview: (payload: CaseReviewRequest, isRetry: boolean) => Promise<CaseReview>;
  onConflict: (note: string) => Promise<void>;
  onSubmissionNotFound: () => void;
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

  const [verdict, setVerdict] = useState<CaseVerdict | null>(
    () => unconfirmed?.payload.verdict ?? null,
  );
  const [evidenceMode, setEvidenceMode] = useState<EvidenceMode>(() => {
    const ev = unconfirmed?.payload.evidence;
    if (!ev) return 'option';
    if (typeof ev !== 'string') return 'note';
    return options.some((o) => o.handle === ev) ? 'option' : 'manual_handle';
  });
  const [selectedHandle, setSelectedHandle] = useState(() => {
    const ev = unconfirmed?.payload.evidence;
    return typeof ev === 'string' && options.some((o) => o.handle === ev) ? ev : '';
  });
  const [notePath, setNotePath] = useState(() => {
    const ev = unconfirmed?.payload.evidence;
    return ev && typeof ev !== 'string' ? ev.note : '';
  });
  const [noteChecksum, setNoteChecksum] = useState(() => {
    const ev = unconfirmed?.payload.evidence;
    return ev && typeof ev !== 'string' ? ev.checksum : '';
  });
  const [lookupBusy, setLookupBusy] = useState(false);
  const [lookupError, setLookupError] = useState<string | null>(null);
  const [manualHandle, setManualHandle] = useState(() => {
    const ev = unconfirmed?.payload.evidence;
    return typeof ev === 'string' && !options.some((o) => o.handle === ev) ? ev : '';
  });
  const [verifiesId, setVerifiesId] = useState(() => unconfirmed?.payload.verifies ?? '');
  const [stage, setStage] = useState<'draft' | 'confirm'>(() =>
    unconfirmed ? 'confirm' : 'draft',
  );
  // Freeze the complete confirmed request payload so retries resend the exact
  // confirmed operation and never silently amend a newly discovered judgment.
  const [confirmedPayload, setConfirmedPayload] = useState<CaseReviewRequest | null>(
    () => unconfirmed?.payload ?? null,
  );
  const [submitting, setSubmitting] = useState(false);
  const [failure, setFailure] = useState<SubmitFailure | null>(() =>
    unconfirmed
      ? {
          code: 'unconfirmed',
          message: unconfirmed.message,
          retryable: true,
          ...(unconfirmed.retryAfter !== undefined ? { retryAfter: unconfirmed.retryAfter } : {}),
        }
      : null,
  );
  const attemptedIdsRef = useRef(
    new Set<string>(unconfirmed ? [unconfirmed.payload.request_id] : []),
  );

  const firstRadioRef = useRef<HTMLInputElement>(null);
  const confirmButtonRef = useRef<HTMLButtonElement>(null);
  const alertRef = useRef<HTMLDivElement>(null);
  const lookupSeqRef = useRef(0);
  const lookupAbortRef = useRef<AbortController | null>(null);
  const latestNotePathRef = useRef(notePath);
  const latestEvidenceModeRef = useRef(evidenceMode);
  const mountedRef = useRef(true);
  const isMounted = () => mountedRef.current;

  useEffect(() => {
    latestNotePathRef.current = notePath;
  }, [notePath]);

  useEffect(() => {
    latestEvidenceModeRef.current = evidenceMode;
  }, [evidenceMode]);

  const cancelNoteLookup = useCallback(() => {
    lookupAbortRef.current?.abort();
    lookupAbortRef.current = null;
    lookupSeqRef.current += 1;
    setLookupBusy(false);
    setLookupError(null);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      lookupAbortRef.current?.abort();
    };
  }, []);

  // Confirm that the underlying amendment and verification targets still match
  // what the reviewer explicitly confirmed.
  const confirmedMatchesCurrent = useMemo(() => {
    if (!confirmedPayload) return false;
    if (confirmedPayload.amends !== myCurrent?.id) return false;
    if (
      confirmedPayload.verifies !== undefined &&
      !summary.verifiableReviews.some((r) => r.id === confirmedPayload.verifies)
    ) {
      return false;
    }
    return true;
  }, [confirmedPayload, myCurrent?.id, summary.verifiableReviews]);

  const targetDrifted = confirmedPayload !== null && !confirmedMatchesCurrent;
  const effectiveStage = stage === 'confirm' && confirmedMatchesCurrent ? 'confirm' : 'draft';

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

  // Reset confirmation and frozen payload whenever the reviewer edits the draft.
  const invalidateRequest = useCallback(() => {
    setConfirmedPayload(null);
    setFailure(null);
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
    const ref = confirmedPayload?.evidence ?? evidenceRef;
    if (!ref) return '';
    if (typeof ref === 'string') {
      const found = options.find((o) => o.handle === ref);
      return found
        ? `${found.role}: ${formatRevisionLabel(found.revision)}`
        : `Handle ${shortId(ref, 16)}`;
    }
    return `${ref.vault}/${ref.note} (${shortId(ref.checksum, 12)})`;
  }, [confirmedPayload?.evidence, evidenceRef, options]);

  const validationReason = useMemo(() => {
    if (disabledReason) return disabledReason;
    if (evidenceMode === 'note' && lookupBusy) {
      return 'Waiting for the note revision lookup to finish.';
    }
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
  }, [disabledReason, evidenceMode, evidenceRef, lookupBusy, verdict]);

  const lookupNoteRevision = async () => {
    const clean = notePath.trim();
    if (!clean) return;
    lookupAbortRef.current?.abort();
    const controller = new AbortController();
    lookupAbortRef.current = controller;
    const seq = ++lookupSeqRef.current;
    setLookupBusy(true);
    setLookupError(null);
    try {
      const result = await bounded(controller.signal, (signal) =>
        api.call('read', { vault: detail.case.scope, note: clean }, { signal }),
      );
      if (
        controller.signal.aborted ||
        !mountedRef.current ||
        seq !== lookupSeqRef.current ||
        latestEvidenceModeRef.current !== 'note' ||
        latestNotePathRef.current.trim() !== clean
      ) {
        return;
      }
      if (!('note' in result.loc) || !isCaseChecksum(result.loc.checksum)) {
        setLookupError('That target did not return a note checksum.');
        return;
      }
      setNoteChecksum(result.loc.checksum);
      invalidateRequest();
    } catch (err) {
      if (
        controller.signal.aborted ||
        !mountedRef.current ||
        seq !== lookupSeqRef.current ||
        latestEvidenceModeRef.current !== 'note' ||
        latestNotePathRef.current.trim() !== clean
      ) {
        return;
      }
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
      if (mountedRef.current && seq === lookupSeqRef.current) {
        setLookupBusy(false);
      }
    }
  };

  const enterConfirm = () => {
    if (validationReason || !verdict || !evidenceRef) return;
    if (evidenceMode !== 'note') cancelNoteLookup();
    setFailure(null);
    const matchesExisting =
      confirmedPayload !== null &&
      confirmedMatchesCurrent &&
      confirmedPayload.verdict === verdict &&
      JSON.stringify(confirmedPayload.evidence) === JSON.stringify(evidenceRef) &&
      confirmedPayload.verifies === activeVerifies;
    if (!matchesExisting) {
      setConfirmedPayload({
        event: detail.case.event,
        candidate: rev.handle,
        verdict,
        evidence: evidenceRef,
        request_id: newReviewRequestId(),
        ...(myCurrent ? { amends: myCurrent.id } : {}),
        ...(activeVerifies ? { verifies: activeVerifies } : {}),
      });
    }
    setStage('confirm');
  };

  const submit = async (forceRetry = false) => {
    if (
      !api.cases ||
      !confirmedPayload ||
      !confirmedMatchesCurrent ||
      submitting ||
      submissionBusy ||
      disabledReason
    ) {
      return;
    }
    const payload = confirmedPayload;
    const isRetry = forceRetry || attemptedIdsRef.current.has(payload.request_id);
    attemptedIdsRef.current.add(payload.request_id);
    setSubmitting(true);
    setFailure(null);

    try {
      await onSubmitReview(payload, isRetry);
      if (!isMounted()) return;
      setSubmitting(false);
    } catch (err) {
      if (!isMounted()) return;
      setSubmitting(false);
      if (err instanceof ApiError) {
        if (err.code === 'case_expired') {
          onExpired();
          return;
        }
        if (err.code === 'not_found') {
          onSubmissionNotFound();
          return;
        }
        if (err.code === 'review_conflict') {
          // Never silently retarget or overwrite: reload history and note state,
          // and discard the confirmed payload so any new attempt requires fresh confirmation.
          setConfirmedPayload(null);
          setStage('draft');
          await onConflict(rev.note);
          if (!isMounted()) return;
          setFailure({
            code: err.code,
            message: payload.verifies
              ? 'Conflict (409): this candidate changed since capture, your latest judgment changed elsewhere, or the selected judgment is not eligible for independent verification (for example, an agent authorized to act for you). Review the updated state before deciding again.'
              : 'Conflict (409): this candidate changed since capture, or your latest judgment changed elsewhere. Review the updated state below before deciding again.',
            retryable: false,
          });
          return;
        }
        const retryable = isAmbiguousSubmissionError(err);
        const info = ambiguousSubmissionMessage(err);
        setFailure({
          code: err.code,
          message: retryable ? info.message : err.message,
          retryable,
          ...(info.retryAfter !== undefined ? { retryAfter: info.retryAfter } : {}),
        });
      } else {
        const info = ambiguousSubmissionMessage(err);
        setFailure({
          code: 'internal',
          message: info.message,
          retryable: true,
        });
      }
    }
  };

  const busy = submitting || submissionBusy;

  return (
    <div
      className="mt-3 flex flex-col gap-3 rounded-md border border-line-control bg-surface-2 p-3 text-sm"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          if (!busy) onClose();
        }
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold text-fg">
          {myCurrent
            ? `Amend judgment (amends ${shortId(myCurrent.id, 8)})`
            : 'Record explicit judgment'}
        </p>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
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

      {targetDrifted ? (
        <p
          role="alert"
          className="rounded-sm border border-warning bg-warning-soft px-3 py-2 text-warning"
        >
          Your latest saved judgment or verification target changed since you confirmed. Review the
          updated judgment above and confirm again before saving.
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
          {failure.retryable && confirmedMatchesCurrent ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" onClick={() => void submit(true)} disabled={busy}>
                {submitting ? 'Retrying…' : 'Retry submission'}
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  setStage('draft');
                  setFailure(null);
                }}
                disabled={busy}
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
                        cancelNoteLookup();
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
                          cancelNoteLookup();
                          setNotePath(e.target.value);
                          setNoteChecksum('');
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
                        cancelNoteLookup();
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
                    cancelNoteLookup();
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
              <p className="text-xs text-fg-muted">
                Verification eligibility (including agent delegation rules) is enforced by the
                server on submission.
              </p>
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
              {confirmedPayload?.amends && myCurrent
                ? `Amend your prior ${VERDICT_LABEL[myCurrent.verdict]} judgment (${shortId(confirmedPayload.amends, 8)}) — prior history stays intact`
                : 'Record new judgment'}
            </dd>
            <dt className="text-fg-muted">Candidate</dt>
            <dd className="font-mono text-xs wrap-anywhere text-fg">{formatRevisionLabel(rev)}</dd>
            <dt className="text-fg-muted">Verdict</dt>
            <dd className="font-semibold text-fg">
              {confirmedPayload ? VERDICT_LABEL[confirmedPayload.verdict] : ''}
            </dd>
            <dt className="text-fg-muted">Evidence</dt>
            <dd className="font-mono text-xs wrap-anywhere text-fg">{evidenceSummary}</dd>
            {confirmedPayload?.verifies ? (
              <>
                <dt className="text-fg-muted">Corroborates</dt>
                <dd className="font-mono text-xs text-fg">
                  {shortId(confirmedPayload.verifies, 12)}
                </dd>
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
              onClick={() => void submit(false)}
              disabled={busy || disabledReason !== null}
            >
              {submitting ? 'Saving judgment…' : 'Confirm and save judgment'}
            </Button>
            <Button
              variant="secondary"
              onClick={() => {
                setStage('draft');
                setFailure(null);
              }}
              disabled={busy}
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
  historyStatus,
  summary,
  editorSummary,
  depKey,
  freshness,
  inspectionStatus,
  skipped,
  unconfirmed,
  editorOpen,
  submissionBusy,
  submitDisabledReason,
  onMarkShown,
  onToggleInspected,
  onToggleSkipped,
  onRetryUnconfirmed,
  onReconcileUnconfirmed,
  onOpenEditor,
  onCloseEditor,
  onSubmitReview,
  onConflict,
  onSubmissionNotFound,
  onExpired,
  cardRef,
  actionButtonRef,
  verdictStatusRef,
}: {
  detail: CaseDetailPage;
  projection: CaseCandidateProjection;
  position: number;
  totalLoaded: number;
  historyStatus: HistoryStatus;
  summary: CandidateReviewSummary | null;
  editorSummary: CandidateReviewSummary;
  depKey: string;
  freshness: RevisionFreshness;
  inspectionStatus: DependentStatus;
  skipped: boolean;
  unconfirmed: UnconfirmedSubmission | null;
  editorOpen: boolean;
  submissionBusy: boolean;
  submitDisabledReason: string | null;
  onMarkShown: () => void;
  onToggleInspected: (checked: boolean) => void;
  onToggleSkipped: (nextSkipped: boolean) => void;
  onRetryUnconfirmed: () => void;
  onReconcileUnconfirmed: () => void;
  onOpenEditor: () => void;
  onCloseEditor: () => void;
  onSubmitReview: (payload: CaseReviewRequest, isRetry: boolean) => Promise<CaseReview>;
  onConflict: (note: string) => Promise<void>;
  onSubmissionNotFound: () => void;
  onExpired: () => void;
  cardRef: (el: HTMLLIElement | null) => void;
  actionButtonRef: (el: HTMLButtonElement | null) => void;
  verdictStatusRef: (el: HTMLDivElement | null) => void;
}) {
  const rev = projection.candidate.revision;
  const label = candidateAccessibleName(rev);
  const validText = formatValidInterval(projection.candidate.valid);
  const inspectBadge = INSPECTION_BADGE[inspectionStatus];

  const myCurrent = summary?.myCurrent ?? null;
  const actionLabel = editorOpen
    ? 'Close judgment form'
    : myCurrent
      ? 'Amend judgment'
      : 'Record judgment';
  const actionBlocked = submissionBusy || (!editorOpen && historyStatus !== 'ready');

  return (
    <li
      ref={cardRef}
      tabIndex={-1}
      data-case-candidate={rev.handle}
      onFocus={onMarkShown}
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
          {historyStatus === 'loading' ? (
            <span className={`${BADGE} border-line bg-surface-2 text-fg-muted`}>
              Verdict: Loading…
            </span>
          ) : historyStatus === 'error' ? (
            <span className={`${BADGE} border-danger bg-danger-soft text-danger`}>
              Verdict: Unknown (unavailable)
            </span>
          ) : unconfirmed ? (
            <span className={`${BADGE} border-warning bg-warning-soft text-warning`}>
              Verdict: Unconfirmed
            </span>
          ) : myCurrent ? (
            <span className={`${BADGE} ${VERDICT_TONE[myCurrent.verdict]}`}>
              Verdict: {VERDICT_LABEL[myCurrent.verdict]}
            </span>
          ) : (
            <span className={`${BADGE} border-line bg-surface-2 text-fg-muted`}>Unreviewed</span>
          )}
          {historyStatus === 'ready' && !myCurrent && !unconfirmed && skipped ? (
            <span className={`${BADGE} border-line-control bg-surface-2 text-fg-muted`}>
              Skipped
            </span>
          ) : null}
          {summary?.hasConflict ? (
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
                {path.map((hop, hopIdx) => {
                  const prev = hopIdx > 0 ? path[hopIdx - 1] : undefined;
                  const showSource = hopIdx === 0 || (prev && prev.to.handle !== hop.from.handle);
                  return (
                    <Fragment
                      key={`${hop.from.handle}-${hop.kind}-${hop.to.handle}-${String(hopIdx)}`}
                    >
                      {hopIdx > 0 ? ' → ' : null}
                      {showSource ? (
                        <>
                          <Link className={LINK} to={revisionInspectHref(hop.from)}>
                            {hop.from.note}
                          </Link>
                          <span className="font-mono text-xs">
                            {' '}
                            (L{String(hop.from.line)}
                            {hop.from.line_id ? ` #^${hop.from.line_id}` : ''})
                          </span>{' '}
                        </>
                      ) : null}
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
                  );
                })}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-fg-muted">No captured path to the corrected line.</p>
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
        {historyStatus === 'loading' ? (
          <p className="text-xs text-fg-muted">Loading saved judgments…</p>
        ) : historyStatus === 'error' ? (
          <p className="text-xs text-danger">
            Saved judgments are unavailable right now. Retry loading verdicts before recording or
            amending a judgment.
          </p>
        ) : unconfirmed && !editorOpen ? (
          <div role="alert" className="flex flex-col gap-2 text-xs text-warning">
            <p className="font-medium">
              Submission outcome unconfirmed ({unconfirmed.message}). The server may have already
              saved your {VERDICT_LABEL[unconfirmed.payload.verdict]} judgment. Retry with the
              preserved request ID or check saved verdicts before deciding again.
            </p>
            <p>
              Last loaded judgment: {myCurrent ? VERDICT_LABEL[myCurrent.verdict] : 'None'}. Retry
              to confirm this submission.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" disabled={submissionBusy} onClick={onRetryUnconfirmed}>
                Retry submission
              </Button>
              <Button
                variant="secondary"
                disabled={submissionBusy}
                onClick={onReconcileUnconfirmed}
              >
                Check saved verdicts
              </Button>
            </div>
          </div>
        ) : summary?.revealed && myCurrent ? (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <p className="text-fg">
                Your saved judgment:{' '}
                <strong className="font-semibold">{VERDICT_LABEL[myCurrent.verdict]}</strong>{' '}
                <span className="text-xs text-fg-muted">
                  ({formatProvenanceLabel(myCurrent.provenance)} · {myCurrent.identity_trust} ·{' '}
                  {myCurrent.recorded_at})
                </span>
              </p>
              {summary.myReviews.length > 1 ? (
                <span className="text-xs text-fg-muted">
                  Amended ({String(summary.myReviews.length)} versions)
                </span>
              ) : null}
            </div>
            <p className="text-xs text-fg-muted">
              Evidence: <span className="font-mono">{formatRevisionLabel(myCurrent.evidence)}</span>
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
                    <span className="font-mono text-fg">{shortId(entry.id, 8)}</span> ·{' '}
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
            variant={myCurrent ? 'secondary' : 'primary'}
            aria-label={`${actionLabel}: ${label}`}
            disabled={actionBlocked}
            onClick={editorOpen ? onCloseEditor : onOpenEditor}
          >
            {actionLabel}
          </Button>
          {historyStatus === 'ready' && !myCurrent && !unconfirmed ? (
            <Button
              variant="ghost"
              aria-label={`${skipped ? 'Unskip' : 'Skip'}: ${label}`}
              disabled={submissionBusy}
              onClick={() => onToggleSkipped(!skipped)}
            >
              {skipped ? 'Unskip' : 'Skip'}
            </Button>
          ) : null}
        </div>
        <Button
          variant={inspectionStatus === 'inspected' ? 'ghost' : 'secondary'}
          data-dependent-toggle={depKey}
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
          summary={editorSummary}
          freshness={freshness}
          unconfirmed={unconfirmed}
          submissionBusy={submissionBusy}
          disabledReason={submitDisabledReason}
          onSubmitReview={onSubmitReview}
          onConflict={onConflict}
          onSubmissionNotFound={onSubmissionNotFound}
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
  showReplacementWarnings = true,
  onAccessLost,
}: {
  event: string;
  listIncomplete?: readonly CaseListIncompleteReason[];
  listGap?: string;
  showReplacementWarnings?: boolean;
  onAccessLost?: () => void;
}) {
  const api = useApi();
  const session = useReadySession();
  const { overlayOpen } = useKeyboard();
  const [params] = useSearchParams();

  const [pages, setPages] = useState<CaseDetailPage[]>([]);
  const [settledGen, setSettledGen] = useState(-1);
  const [reviewsGen, setReviewsGen] = useState(-1);
  const [caseError, setCaseError] = useState<{
    kind: 'access' | 'expired' | 'unavailable';
    message: string;
  } | null>(null);
  const [acknowledgement, setAcknowledgement] = useState('');
  const [refusal, setRefusal] = useState<'refused' | 'unknown' | null>(null);
  const [revalidatingAccess, setRevalidatingAccess] = useState(false);
  const [submissionNotice, setSubmissionNotice] = useState<string | null>(null);
  const [restarted, setRestarted] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreFailed, setMoreFailed] = useState<string | null>(null);

  const [reviews, setReviews] = useState<CaseReview[] | null>(null);
  const [lastKnownReviews, setLastKnownReviews] = useState<CaseReview[]>([]);
  const [reviewsError, setReviewsError] = useState<string | null>(null);
  const [noteReads, setNoteReads] = useState<Record<string, ReadResult | null>>({});

  const [openEditorHandle, setOpenEditorHandle] = useState<string | null>(null);
  const [submittingHandle, setSubmittingHandle] = useState<string | null>(null);
  const [unconfirmedSubmissions, setUnconfirmedSubmissions] = useState<
    Record<string, UnconfirmedSubmission>
  >({});
  const [announcement, setAnnouncement] = useState('');
  const [generation, setGeneration] = useState(0);

  const mountedRef = useRef(true);
  const generationRef = useRef(generation);
  const reviewsGenRef = useRef(reviewsGen);
  const submitAbortRef = useRef<AbortController | null>(null);
  const submittingRef = useRef<string | null>(null);
  const loadingMoreRef = useRef<AbortController | null>(null);
  const reviewsSeqRef = useRef(0);
  const reviewsAbortRef = useRef<AbortController | null>(null);
  const revalidateAbortRef = useRef<AbortController | null>(null);
  const noteSeqRef = useRef(new Map<string, number>());
  const noteAbortRef = useRef(new Map<string, AbortController>());
  const loadMoreButtonRef = useRef<HTMLButtonElement>(null);
  const cardRefs = useRef(new Map<string, HTMLLIElement | null>());
  const actionButtonRefs = useRef(new Map<string, HTMLButtonElement | null>());
  const verdictStatusRefs = useRef(new Map<string, HTMLDivElement | null>());
  const pendingVerdictFocus = useRef<string | null>(null);
  const fetchedNotesRef = useRef(new Set<string>());

  // Close, links, other cases and Back all navigate through the router. A new
  // session or document would also destroy the only copy of a frozen retry.
  const { activeReviewRef } = useSession();
  const hasUnconfirmed = Object.keys(unconfirmedSubmissions).length > 0;
  const canLeave = useCallback(() => {
    if (submittingRef.current !== null) return false;
    return (
      !hasUnconfirmed ||
      window.confirm(
        'A judgment is unconfirmed. Leaving discards the retry request. Stay to retry with the same request ID, or leave and check saved verdicts later.',
      )
    );
  }, [hasUnconfirmed]);
  const blocker = useBlocker(() => !canLeave());
  useEffect(() => {
    if (blocker.state === 'blocked') blocker.reset();
  }, [blocker]);

  useLayoutEffect(() => {
    const pending = submittingHandle !== null || hasUnconfirmed;
    if (!pending && !acknowledgement && !refusal) return;
    if (activeReviewRef) {
      activeReviewRef.current = {
        canLeave,
        outcome: hasUnconfirmed ? 'unknown' : acknowledgement ? 'saved' : refusal,
      };
    }
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    if (pending) window.addEventListener('beforeunload', warn);
    return () => {
      window.removeEventListener('beforeunload', warn);
      if (activeReviewRef) activeReviewRef.current = null;
    };
  }, [acknowledgement, canLeave, hasUnconfirmed, refusal, activeReviewRef, submittingHandle]);

  useEffect(() => {
    mountedRef.current = true;
    const noteAborts = noteAbortRef.current;
    return () => {
      mountedRef.current = false;
      submitAbortRef.current?.abort();
      loadingMoreRef.current?.abort();
      loadingMoreRef.current = null;
      reviewsAbortRef.current?.abort();
      revalidateAbortRef.current?.abort();
      for (const c of noteAborts.values()) c.abort();
      noteAborts.clear();
    };
  }, []);

  useEffect(() => {
    generationRef.current = generation;
  }, [generation]);

  useEffect(() => {
    reviewsGenRef.current = reviewsGen;
  }, [reviewsGen]);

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

  // Separate browser-local presentation order, viewport shown tracking, and skips.
  const {
    session: caseSession,
    kept: sessionKept,
    truncated: sessionTruncated,
    recordOrder,
    recordShown,
    setSkipped,
    setActive,
  } = useCaseSession(session, caseScope);

  const clearRestrictedData = useCallback((reason: 'unavailable' | 'access' | 'expired') => {
    loadingMoreRef.current?.abort();
    loadingMoreRef.current = null;
    setLoadingMore(false);
    reviewsAbortRef.current?.abort();
    reviewsSeqRef.current += 1;
    revalidateAbortRef.current?.abort();
    for (const c of noteAbortRef.current.values()) c.abort();
    noteAbortRef.current.clear();
    noteSeqRef.current.clear();
    setPages([]);
    setReviews(null);
    setLastKnownReviews([]);
    reviewsGenRef.current = -1;
    setReviewsGen(-1);
    setNoteReads({});
    fetchedNotesRef.current.clear();
    setOpenEditorHandle(null);
    setSubmissionNotice(null);
    setAnnouncement('');
    setAcknowledgement('');
    setReviewsError(null);
    submitAbortRef.current?.abort();
    submittingRef.current = null;
    setSubmittingHandle(null);
    // Withhold the case on any read failure. Only access loss or expiry
    // invalidates a confirmed request for this session and event.
    if (reason !== 'unavailable') setUnconfirmedSubmissions({});
    setRevalidatingAccess(false);
  }, []);

  const handleFatalCaseError = useCallback(
    (err: unknown, saved = false) => {
      const receipt = saved ? 'Judgment saved. The latest verdict is unavailable. ' : '';
      if (err instanceof ApiError) {
        if (err.code === 'not_found') {
          clearRestrictedData('access');
          setCaseError({
            kind: 'access',
            message:
              receipt +
              'This revision case is unavailable with your current access. Your grant or vault access may have changed.',
          });
          onAccessLost?.();
          return;
        }
        if (err.code === 'case_expired') {
          clearRestrictedData('expired');
          setCaseError({
            kind: 'expired',
            message: receipt + 'This revision case has expired and can no longer be reviewed.',
          });
          return;
        }
        clearRestrictedData('unavailable');
        setCaseError({
          kind: 'unavailable',
          message: err.message,
        });
        return;
      }
      clearRestrictedData('unavailable');
      setCaseError({
        kind: 'unavailable',
        message: 'Could not load this revision case.',
      });
    },
    [clearRestrictedData, onAccessLost],
  );

  // Sequenced and cancellable history read so older responses can never
  // overwrite newer saved judgments.
  const fetchReviews = useCallback(
    async (
      externalSignal?: AbortSignal,
      forGeneration?: number,
      savedNotice = '',
    ): Promise<'ok' | 'fatal' | 'error' | 'aborted'> => {
      const casesApi = api.cases;
      if (!casesApi) return 'error';
      reviewsAbortRef.current?.abort();
      const controller = new AbortController();
      reviewsAbortRef.current = controller;
      const onExternalAbort = () => controller.abort();
      externalSignal?.addEventListener('abort', onExternalAbort);
      const seq = ++reviewsSeqRef.current;
      const activeGen = forGeneration ?? generationRef.current;
      setAcknowledgement(savedNotice);

      try {
        const history = await bounded(controller.signal, (signal) =>
          casesApi.readReviews(event, { signal }),
        );
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          seq !== reviewsSeqRef.current ||
          activeGen !== generationRef.current
        ) {
          return 'aborted';
        }
        setAcknowledgement('');
        if (savedNotice) setAnnouncement(savedNotice);
        setReviews(history.reviews);
        setLastKnownReviews(history.reviews);
        setReviewsError(null);
        reviewsGenRef.current = activeGen;
        setReviewsGen(activeGen);
        return 'ok';
      } catch (err) {
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          seq !== reviewsSeqRef.current ||
          activeGen !== generationRef.current
        ) {
          return 'aborted';
        }
        if (err instanceof ApiError && (err.code === 'not_found' || err.code === 'case_expired')) {
          handleFatalCaseError(err, !!savedNotice);
          return 'fatal';
        }
        setAcknowledgement('');
        setReviews(null);
        const reason = err instanceof ApiError ? ` (${err.message})` : '';
        setReviewsError(
          `${savedNotice}Saved verdicts could not be loaded${reason}. Do not assume this case is unreviewed.`,
        );
        return 'error';
      } finally {
        externalSignal?.removeEventListener('abort', onExternalAbort);
      }
    },
    [api.cases, event, handleFatalCaseError],
  );

  // Immediately withhold the restricted case on submission 404 and restore only
  // after read authorization succeeds cleanly.
  const revalidateAfterSubmissionNotFound = useCallback(async () => {
    const casesApi = api.cases;
    if (!casesApi) return;
    revalidateAbortRef.current?.abort();
    const controller = new AbortController();
    revalidateAbortRef.current = controller;
    setRevalidatingAccess(true);
    setOpenEditorHandle(null);
    setSubmittingHandle(null);
    try {
      await bounded(controller.signal, (signal) =>
        casesApi.readCase(event, { limit: 1 }, { signal }),
      );
      if (controller.signal.aborted) return;
      const historyOutcome = await fetchReviews(controller.signal);
      if (historyOutcome === 'aborted' || historyOutcome === 'fatal') {
        return;
      }
      if (historyOutcome !== 'ok') {
        clearRestrictedData('unavailable');
        setCaseError({
          kind: 'unavailable',
          message:
            'Your submission was refused and read access could not be re-verified. Try again to reload.',
        });
        return;
      }
      setRevalidatingAccess(false);
      setRefusal(null);
      setSubmissionNotice(
        'Submission refused (404): your review permission may have been revoked, or the chosen evidence is outside this capture.',
      );
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ApiError && (err.code === 'not_found' || err.code === 'case_expired')) {
        handleFatalCaseError(err);
        return;
      }
      clearRestrictedData('unavailable');
      setCaseError({
        kind: 'unavailable',
        message:
          'Your submission was refused and read access could not be re-verified. Try again to reload.',
      });
    }
  }, [api.cases, clearRestrictedData, event, fetchReviews, handleFatalCaseError]);

  // Load page 1 of the case and its ordered review history from the service.
  useEffect(() => {
    const casesApi = api.cases;
    if (!casesApi) return;
    const controller = new AbortController();
    fetchedNotesRef.current.clear();

    void (async () => {
      try {
        const page = await bounded(controller.signal, (signal) =>
          casesApi.readCase(event, { limit: PAGE_LIMIT }, { signal }),
        );
        if (controller.signal.aborted) return;
        setCaseError(null);
        setRefusal(null);
        setMoreFailed(null);
        setReviewsError(null);
        setSubmissionNotice(null);
        setRevalidatingAccess(false);
        setPages([page]);
        setSettledGen(generation);
        await fetchReviews(controller.signal, generation);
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

  const orderedHandlesKey = useMemo(() => orderedHandles.join(','), [orderedHandles]);

  // Persist assigned presentation order (separate from which cards were actually shown).
  useEffect(() => {
    if (!caseScope || orderedHandles.length === 0) return;
    recordOrder(orderedHandles);
  }, [caseScope, orderedHandles, recordOrder]);

  // Track actual viewport exposure separately from assigned order using IntersectionObserver.
  // Reconnect whenever the card list remounts after loading or access revalidation.
  useEffect(() => {
    if (!caseScope || !orderedHandlesKey || caseLoading || revalidatingAccess) return;
    if (typeof globalThis.IntersectionObserver !== 'function') return;
    const observer = new globalThis.IntersectionObserver(
      (entries) => {
        const visible: string[] = [];
        for (const entry of entries) {
          if (!entry.isIntersecting || entry.intersectionRatio < 0.1) continue;
          const handle = (entry.target as HTMLElement).dataset['caseCandidate'];
          if (handle) visible.push(handle);
        }
        if (visible.length > 0) recordShown(visible);
      },
      { threshold: 0.1 },
    );
    for (const handle of orderedHandlesKey.split(',')) {
      const el = cardRefs.current.get(handle);
      if (el) observer.observe(el);
    }
    return () => {
      observer.disconnect();
    };
  }, [caseLoading, caseScope, orderedHandlesKey, recordShown, revalidatingAccess]);

  // Read authorized note contents with per-note sequencing/cancellation shared across
  // initial loads, 409 conflict refreshes, and external memory edits so older reads
  // never overwrite newer freshness checks.
  const refreshNote = useCallback(
    async (vault: string, note: string, externalSignal?: AbortSignal) => {
      if (!session.vaults.read.includes(vault)) return;
      const key = `${vault}\n${note}`;
      noteAbortRef.current.get(key)?.abort();
      const controller = new AbortController();
      noteAbortRef.current.set(key, controller);
      const onExternalAbort = () => controller.abort();
      externalSignal?.addEventListener('abort', onExternalAbort);
      const seq = (noteSeqRef.current.get(key) ?? 0) + 1;
      noteSeqRef.current.set(key, seq);
      try {
        const result = await bounded(controller.signal, (signal) =>
          api.call('read', { vault, note, verbosity: 'detailed', max_lines: 2000 }, { signal }),
        );
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          noteSeqRef.current.get(key) !== seq
        ) {
          return;
        }
        fetchedNotesRef.current.add(key);
        setNoteReads((prev) => ({ ...prev, [key]: result }));
      } catch {
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          noteSeqRef.current.get(key) !== seq
        ) {
          return;
        }
        fetchedNotesRef.current.add(key);
        setNoteReads((prev) => ({ ...prev, [key]: null }));
      } finally {
        externalSignal?.removeEventListener('abort', onExternalAbort);
        if (noteAbortRef.current.get(key) === controller) {
          noteAbortRef.current.delete(key);
        }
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
    const noteSeq = noteSeqRef.current;
    const noteAborts = noteAbortRef.current;
    for (const key of noteTargetsKey.split('\0')) {
      if (fetchedNotesRef.current.has(key)) continue;
      const [vault = '', note = ''] = key.split('\n');
      if (!vault || !note || !session.vaults.read.includes(vault)) continue;
      noteAborts.get(key)?.abort();
      const reqController = new AbortController();
      noteAborts.set(key, reqController);
      const onOuterAbort = () => reqController.abort();
      controller.signal.addEventListener('abort', onOuterAbort);
      const seq = (noteSeq.get(key) ?? 0) + 1;
      noteSeq.set(key, seq);
      void bounded(reqController.signal, (signal) =>
        api.call('read', { vault, note, verbosity: 'detailed', max_lines: 2000 }, { signal }),
      )
        .then(
          (result) => {
            if (reqController.signal.aborted || !mountedRef.current || noteSeq.get(key) !== seq) {
              return;
            }
            fetchedNotesRef.current.add(key);
            setNoteReads((prev) => ({ ...prev, [key]: result }));
          },
          () => {
            if (reqController.signal.aborted || !mountedRef.current || noteSeq.get(key) !== seq) {
              return;
            }
            fetchedNotesRef.current.add(key);
            setNoteReads((prev) => ({ ...prev, [key]: null }));
          },
        )
        .finally(() => {
          controller.signal.removeEventListener('abort', onOuterAbort);
          if (noteAborts.get(key) === reqController) noteAborts.delete(key);
        });
    }
    return () => {
      controller.abort();
    };
  }, [api, generation, noteTargetsKey, session.vaults.read]);

  // On external memory edits, refresh all loaded and pending note targets without clobbering an open draft.
  useMemoryRefresh(() => {
    if (!firstPage || !noteTargetsKey) return;
    for (const key of noteTargetsKey.split('\0')) {
      const [vault = '', note = ''] = key.split('\n');
      if (vault && note) void refreshNote(vault, note);
    }
  });

  const cancelLoadMore = useCallback(() => {
    loadingMoreRef.current?.abort();
    loadingMoreRef.current = null;
    setLoadingMore(false);
    loadMoreButtonRef.current?.focus();
  }, []);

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

  const restartCase = useCallback(
    (wasExpiredCursor: boolean) => {
      if (submittingRef.current !== null) return;
      clearRestrictedData('unavailable');
      setReviewsError(null);
      setRestarted(wasExpiredCursor);
      setGeneration((g) => g + 1);
    },
    [clearRestrictedData],
  );

  const clearUnconfirmed = useCallback((handle: string) => {
    setUnconfirmedSubmissions((prev) => {
      if (!(handle in prev)) return prev;
      return Object.fromEntries(Object.entries(prev).filter(([key]) => key !== handle));
    });
  }, []);

  const isSubmittingNow = () => submittingRef.current !== null;

  const submitCandidateReview = useCallback(
    async (
      handle: string,
      rev: CaseLineRevision,
      payload: CaseReviewRequest,
      isRetry: boolean,
    ): Promise<CaseReview> => {
      const casesApi = api.cases;
      if (!casesApi) {
        throw new ApiError(503, 'case_unavailable', 'Revision cases are unavailable.');
      }
      const activeGen = generationRef.current;
      // Enforce strict mutual exclusion across card retries and open editors, and
      // never cancel an in-flight history reconciliation after a conflict or retry.
      if (submittingRef.current !== null || reviewsGenRef.current !== activeGen) {
        throw new ApiError(
          409,
          'case_unavailable',
          'Wait for the active judgment submission or history reconciliation to finish.',
        );
      }
      // Abort any in-flight pagination and background history fetch so neither
      // a cursor_expired restart nor a stale history 503 disturbs this submission.
      loadingMoreRef.current?.abort();
      loadingMoreRef.current = null;
      setLoadingMore(false);
      reviewsAbortRef.current?.abort();
      reviewsSeqRef.current += 1;
      setAcknowledgement('');
      submittingRef.current = handle;
      setSubmittingHandle(handle);
      const controller = new AbortController();
      submitAbortRef.current = controller;
      try {
        const saved = await bounded(controller.signal, (signal) =>
          casesApi.submitReview(payload, { signal }),
        );
        if (!mountedRef.current) return saved;
        clearUnconfirmed(handle);
        // If a generation change raced with settlement, reconcile the active generation.
        if (activeGen !== generationRef.current) {
          void fetchReviews(undefined, generationRef.current);
          return saved;
        }
        setSubmissionNotice(null);
        setSkipped(handle, false);
        const savedNotice = `The service saved your ${VERDICT_LABEL[saved.verdict]} judgment for ${candidateAccessibleName(rev)}. `;
        if (isRetry) {
          // An exact retry may return an older already-committed record that has since
          // been amended elsewhere. Reconcile authoritative history before claiming
          // which verdict is current.
          reviewsGenRef.current = -1;
          setReviewsGen(-1);
        } else {
          setReviews((prev) => {
            if (prev === null) return null;
            return prev.some((r) => r.id === saved.id) ? prev : [...prev, saved];
          });
          setLastKnownReviews((prev) =>
            prev.some((r) => r.id === saved.id) ? prev : [...prev, saved],
          );
        }
        setOpenEditorHandle((cur) => {
          if (cur === handle) {
            pendingVerdictFocus.current = handle;
            return null;
          }
          return cur;
        });
        // Acknowledgement ends the write. History only determines the current verdict.
        void fetchReviews(undefined, activeGen, savedNotice);
        return saved;
      } catch (err) {
        if (mountedRef.current && activeGen === generationRef.current) {
          if (isAmbiguousSubmissionError(err)) {
            const info = ambiguousSubmissionMessage(err);
            setUnconfirmedSubmissions((prev) => ({
              ...prev,
              [handle]: {
                payload,
                message: info.message,
                ...(info.retryAfter !== undefined ? { retryAfter: info.retryAfter } : {}),
              },
            }));
          } else if (err instanceof ApiError && err.code === 'not_found') {
            // Refusing a retry says nothing about the earlier attempt.
            setRefusal(isRetry ? 'unknown' : 'refused');
          } else {
            clearUnconfirmed(handle);
            if (err instanceof ApiError && err.code === 'review_conflict') {
              // Immediately invalidate cached verdicts on 409 so no candidate appears
              // definitively unreviewed and no concurrent submission cancels reconciliation.
              reviewsGenRef.current = -1;
              setReviewsGen(-1);
            }
          }
        }
        throw err;
      } finally {
        submitAbortRef.current = null;
        if (submittingRef.current === handle) submittingRef.current = null;
        if (mountedRef.current) {
          setSubmittingHandle((cur) => (cur === handle ? null : cur));
        }
      }
    },
    [api.cases, clearUnconfirmed, fetchReviews, setSkipped],
  );

  const loadMore = async () => {
    const casesApi = api.cases;
    const last = pages.at(-1);
    if (
      !casesApi ||
      !last?.more ||
      !last.cursor ||
      loadingMoreRef.current ||
      submittingRef.current !== null
    ) {
      return;
    }
    const activeGen = generationRef.current;
    const controller = new AbortController();
    loadingMoreRef.current = controller;
    setLoadingMore(true);
    setMoreFailed(null);
    try {
      const cursor = last.cursor;
      const nextPage = await bounded(controller.signal, (signal) =>
        casesApi.readCase(event, { cursor, limit: PAGE_LIMIT }, { signal }),
      );
      if (controller.signal.aborted || !mountedRef.current || generationRef.current !== activeGen) {
        return;
      }
      setPages((prev) => [...prev, nextPage]);
      setRestarted(false);
    } catch (err) {
      if (controller.signal.aborted || !mountedRef.current || generationRef.current !== activeGen) {
        return;
      }
      if (err instanceof ApiError) {
        if (err.code === 'cursor_expired') {
          if (isSubmittingNow()) return;
          restartCase(true);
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
      if (loadingMoreRef.current === controller) {
        loadingMoreRef.current = null;
        if (mountedRef.current) setLoadingMore(false);
      }
    }
  };

  if (caseLoading) {
    return <p role="status">Loading captured revision case…</p>;
  }

  const refusalMessage =
    refusal === 'unknown' ? 'We do not know whether this was saved.' : 'Judgment not saved.';
  if (revalidatingAccess) {
    return <p role="status">{refusalMessage} Re-checking case access…</p>;
  }

  if (caseError) {
    return (
      <div
        role="alert"
        className="flex flex-col gap-2 rounded-md border border-danger bg-danger-soft p-3 text-sm text-danger"
      >
        <p>{caseError.message}</p>
        {refusal ? (
          <p>{refusalMessage} Check saved judgments when access returns before submitting again.</p>
        ) : null}
        {hasUnconfirmed ? (
          <p>A judgment is still unconfirmed. Choose Try again to recover the same request ID.</p>
        ) : null}
        {caseError.kind !== 'expired' ? (
          <div>
            <Button variant="secondary" onClick={() => restartCase(false)}>
              Try again
            </Button>
          </div>
        ) : null}
      </div>
    );
  }

  if (!firstPage) return null;

  const historyStatus: HistoryStatus = reviewsError
    ? 'error'
    : reviews === null || reviewsGen !== generation
      ? 'loading'
      : 'ready';

  const gaps = caseGapMessages(pages, listIncomplete, listGap);
  const lastPage = pages.at(-1);
  const skippedSet = new Set(caseSession.skipped);
  const shownSet = new Set(caseSession.shown);

  const priorRead = noteReads[`${firstPage.before.prior.vault}\n${firstPage.before.prior.note}`];
  const corrRead =
    noteReads[`${firstPage.correction.revision.vault}\n${firstPage.correction.revision.note}`];
  const priorFresh = checkRevisionFreshness(
    firstPage.before.prior,
    priorRead ?? undefined,
    firstPage.correction.revision.vault === firstPage.before.prior.vault &&
      firstPage.correction.revision.note === firstPage.before.prior.note
      ? firstPage.correction.revision.checksum
      : undefined,
  );
  const corrFresh = checkRevisionFreshness(firstPage.correction.revision, corrRead ?? undefined);

  // Replacement warnings when opened via a bare ?event=<id> URL (without route coordinates
  // that CorrectionImpact already inspects).
  const corrRev = firstPage.correction.revision;
  const priorRev = firstPage.before.prior;
  const sameCorrNote = (loc: NoteLoc) =>
    loc.vault === corrRev.vault && loc.note === corrRev.note && !loc.cut;
  const readableRepl = (loc: NoteLoc) =>
    !loc.cut &&
    session.vaults.read.includes(loc.vault) &&
    !(sameCorrNote(loc) && corrRev.line_id && loc.line_id === corrRev.line_id);
  const liveCorrLine =
    showReplacementWarnings && corrRev.line_id
      ? corrRead?.lines?.find((l) => sameCorrNote(l.loc) && l.loc.line_id === corrRev.line_id)
      : undefined;
  const livePriorLine =
    showReplacementWarnings && priorRev.line_id
      ? priorRead?.lines?.find(
          (l) =>
            l.loc.vault === priorRev.vault &&
            l.loc.note === priorRev.note &&
            !l.loc.cut &&
            l.loc.line_id === priorRev.line_id,
        )
      : undefined;
  const directReplacements = uniqueReplacementLocs(
    (liveCorrLine?.superseded_by ?? []).filter(readableRepl),
  );
  const directReplIds = new Set(
    directReplacements.map((loc) =>
      JSON.stringify([loc.vault, loc.note, loc.line_id ?? loc.lines ?? null]),
    ),
  );
  const otherReplacements = uniqueReplacementLocs(
    (livePriorLine?.superseded_by ?? []).filter(
      (loc) =>
        readableRepl(loc) &&
        !directReplIds.has(JSON.stringify([loc.vault, loc.note, loc.line_id ?? loc.lines ?? null])),
    ),
  );

  const summaries = new Map<string, CandidateReviewSummary>();
  let judgedCount = 0;
  let unconfirmedCount = 0;
  let skippedUnreviewedCount = 0;
  if (historyStatus === 'ready' && reviews !== null) {
    for (const item of orderedItems) {
      const handle = item.candidate.revision.handle;
      const summary = summarizeCandidateReviews(reviews, handle, session.caller);
      summaries.set(handle, summary);
      if (handle in unconfirmedSubmissions) {
        unconfirmedCount += 1;
      } else if (summary.myCurrent) {
        judgedCount += 1;
      } else if (skippedSet.has(handle)) {
        skippedUnreviewedCount += 1;
      }
    }
  }

  const unreviewedCount = orderedItems.length - judgedCount - unconfirmedCount;
  const shownLoadedCount = orderedItems.filter((item) =>
    shownSet.has(item.candidate.revision.handle),
  ).length;

  const inspectionRows = orderedItems.map((item) => ({
    key: candidateDependentKey(item.candidate.revision),
    revision: item.candidate.revision.checksum,
  }));
  const progress = summarizeProgress(inspectionRows, inspected);

  const submitDisabledReason =
    historyStatus === 'error'
      ? 'Reload saved verdicts before submitting so existing history is not missed.'
      : historyStatus === 'loading'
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
          disabled={submittingHandle !== null}
          onClick={() => restartCase(false)}
        >
          Refresh case
        </Button>
      </div>

      {submittingHandle !== null ? (
        <p role="status" className="text-sm text-fg-muted">
          Saving judgment. If there is no reply within 30 seconds, you can retry or leave.
          {session.mode === 'hosted'
            ? ' You can sign out now. Signing out discards the retry request.'
            : null}
        </p>
      ) : null}
      {acknowledgement ? <p role="status">{acknowledgement}Checking the latest verdict…</p> : null}
      {historyStatus === 'ready' &&
      Object.keys(unconfirmedSubmissions).length > unconfirmedCount ? (
        <p role="alert" className="text-sm text-warning">
          An unconfirmed judgment is outside the loaded candidates. Load its page to retry.
        </p>
      ) : null}

      {showReplacementWarnings && directReplacements.length > 0 ? (
        <div
          role="status"
          className="flex flex-col gap-2 rounded-md border border-warning bg-warning-soft p-3 text-sm text-fg"
        >
          <p className="font-medium text-warning">
            This correction was replaced by a newer correction.
          </p>
          <p>
            Personal progress from this correction does not carry over. Check the replacement
            correction to review dependents against the latest decision.
          </p>
          <div className="flex flex-wrap gap-3">
            {directReplacements.map((by) =>
              sameCorrNote(by) && by.line_id && corrRev.line_id ? (
                <Link
                  key={`${by.vault}\n${by.note}\n${by.line_id}`}
                  className={LINK}
                  to={{
                    search: replacementSearch(params, {
                      vault: corrRev.vault,
                      note: corrRev.note,
                      line: corrRev.line_id,
                      correction: by.line_id,
                    }),
                  }}
                >
                  Check replacement correction ({by.line_id})
                </Link>
              ) : (
                <Link
                  key={`${by.vault}\n${by.note}\n${by.line_id ?? by.lines?.join('-') ?? ''}`}
                  className={LINK}
                  to={inspectLineHref(by)}
                >
                  Inspect replacement in {by.note}
                </Link>
              ),
            )}
          </div>
        </div>
      ) : null}

      {showReplacementWarnings && otherReplacements.length > 0 ? (
        <div
          role="status"
          className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 text-sm text-fg"
        >
          <p>
            Another replacement exists for the original line. Personal progress is tracked
            separately for each correction.
          </p>
          <div className="flex flex-wrap gap-3">
            {otherReplacements.map((by) =>
              by.vault === priorRev.vault &&
              by.note === priorRev.note &&
              !by.cut &&
              by.line_id &&
              priorRev.line_id ? (
                <Link
                  key={`${by.vault}\n${by.note}\n${by.line_id}`}
                  className={LINK}
                  to={{
                    search: replacementSearch(params, {
                      vault: priorRev.vault,
                      note: priorRev.note,
                      line: priorRev.line_id,
                      correction: by.line_id,
                    }),
                  }}
                >
                  Check replacement correction ({by.line_id})
                </Link>
              ) : (
                <Link
                  key={`${by.vault}\n${by.note}\n${by.line_id ?? by.lines?.join('-') ?? ''}`}
                  className={LINK}
                  to={inspectLineHref(by)}
                >
                  Inspect replacement in {by.note}
                </Link>
              ),
            )}
          </div>
        </div>
      ) : null}

      {restarted ? (
        <p
          role="status"
          className="rounded-md border border-warning bg-warning-soft p-3 text-sm text-warning"
        >
          Access or case state changed while paging. Reloaded from page 1 while keeping your
          assigned candidate order.
        </p>
      ) : null}

      {submissionNotice ? (
        <p
          role="alert"
          className="rounded-md border border-danger bg-danger-soft p-3 text-sm text-danger"
        >
          {submissionNotice}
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
              <strong>Saved judgments (service):</strong>{' '}
              {historyStatus === 'loading' ? (
                'Loading…'
              ) : historyStatus === 'error' ? (
                'Unavailable — cannot verify which candidates were judged.'
              ) : (
                <>
                  {String(judgedCount)} judged · {String(unreviewedCount)} unreviewed
                  {unconfirmedCount > 0 ? ` · ${String(unconfirmedCount)} unconfirmed` : ''}
                  {skippedUnreviewedCount > 0 ? ` (${String(skippedUnreviewedCount)} skipped)` : ''}
                  .
                </>
              )}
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
        {sessionTruncated ? (
          <p role="status" className="text-xs text-warning">
            Local presentation and exposure tracking reached its {String(MAX_HANDLES_PER_CASE)}
            -candidate bound for this case. Service verdicts remain unaffected.
          </p>
        ) : null}
      </div>

      {orderedItems.length > 0 ? (
        <ol aria-label="Eligible pre-change decisions" className="flex flex-col gap-3">
          {orderedItems.map((item, idx) => {
            const rev = item.candidate.revision;
            const handle = rev.handle;
            const depKey = candidateDependentKey(rev);
            const summary = historyStatus === 'ready' ? (summaries.get(handle) ?? null) : null;
            const editorSummary =
              summary ??
              (openEditorHandle === handle
                ? summarizeCandidateReviews(lastKnownReviews, handle, session.caller)
                : EMPTY_SUMMARY);
            const unconfirmed = unconfirmedSubmissions[handle] ?? null;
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
                historyStatus={historyStatus}
                summary={summary}
                editorSummary={editorSummary}
                depKey={depKey}
                freshness={freshness}
                inspectionStatus={inspStatus}
                skipped={skippedSet.has(handle)}
                unconfirmed={unconfirmed}
                editorOpen={openEditorHandle === handle}
                submissionBusy={submittingHandle !== null}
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
                onMarkShown={() => {
                  recordShown([handle]);
                }}
                onToggleInspected={(checked) => {
                  recordShown([handle]);
                  setInspected(depKey, rev.checksum, checked);
                }}
                onToggleSkipped={(nextSkipped) => {
                  recordShown([handle]);
                  const res = setSkipped(handle, nextSkipped);
                  if (!res.applied) {
                    setAnnouncement(
                      `Could not record skip for ${candidateAccessibleName(rev)} because local tracking reached its limit.`,
                    );
                    return;
                  }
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
                onRetryUnconfirmed={() => {
                  if (!unconfirmed || submittingHandle !== null) return;
                  void submitCandidateReview(handle, rev, unconfirmed.payload, true).catch(
                    (err: unknown) => {
                      if (err instanceof ApiError) {
                        if (err.code === 'case_expired') {
                          clearRestrictedData('expired');
                          setCaseError({
                            kind: 'expired',
                            message:
                              'This revision case has expired and can no longer be reviewed.',
                          });
                          return;
                        }
                        if (err.code === 'not_found') {
                          void revalidateAfterSubmissionNotFound();
                          return;
                        }
                        if (err.code === 'review_conflict') {
                          setSubmissionNotice(
                            'Conflict (409): this candidate changed since capture, or your latest judgment changed elsewhere. Reloaded saved judgments.',
                          );
                          void Promise.all([fetchReviews(), refreshNote(rev.vault, rev.note)]);
                        } else if (!isAmbiguousSubmissionError(err)) {
                          setSubmissionNotice(`Judgment not saved: ${err.message}`);
                        }
                      }
                    },
                  );
                }}
                onReconcileUnconfirmed={() => {
                  if (submittingHandle !== null) return;
                  // History has no request IDs. Only an exact retry can
                  // establish whether this submission was committed.
                  void fetchReviews();
                }}
                onOpenEditor={() => {
                  if (submittingHandle !== null) return;
                  recordShown([handle]);
                  setSubmissionNotice(null);
                  setActive(handle);
                  setOpenEditorHandle(handle);
                }}
                onCloseEditor={() => {
                  if (submittingHandle !== null) return;
                  setOpenEditorHandle(null);
                  actionButtonRefs.current.get(handle)?.focus();
                }}
                onSubmitReview={(payload, isRetry) =>
                  submitCandidateReview(handle, rev, payload, isRetry)
                }
                onConflict={async (note) => {
                  await Promise.all([fetchReviews(), refreshNote(rev.vault, note)]);
                }}
                onSubmissionNotFound={() => {
                  void revalidateAfterSubmissionNotFound();
                }}
                onExpired={() => {
                  clearRestrictedData('expired');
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
              disabled={submittingHandle !== null}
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
