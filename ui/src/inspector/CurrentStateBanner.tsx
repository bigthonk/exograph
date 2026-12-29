// Prominent current-state banner for a selected or deep-linked line in the Inspector
// (issue #970). Retains historical context, warns before a reader copies an obsolete,
// withdrawn, disputed, or unverifiable choice, avoids any transient `Current` badge while
// loading, withholds hidden successors, shows branches/conflicts without picking a winner,
// respects Retry-After delays on retries, and offers separate actions to inspect the
// historical citation and follow the applicable successor.

import { useId } from 'react';
import { Link as RouterLink } from 'react-router';

import type { NoteLoc, ObsLine } from '../api/generated';
import { useRetryAfter } from '../api/useRetryAfter';
import { Button } from '../components/Button';
import { LineText, inspectLineHref, parseLine } from '../provenance';
import type {
  ApplicableSuccessor,
  CitationSummary,
  CurrentState,
  CurrentStateEvaluation,
  ReadableLineRef,
  UpcomingChange,
} from './current-state';
import type { CurrentStateQuery } from './useCurrentState';

const CONTAINER_STYLE: Record<CurrentState | 'loading', string> = {
  loading: 'border-line bg-surface-2',
  current: 'border-success bg-success-soft',
  replaced: 'border-warning bg-warning-soft',
  withdrawn: 'border-danger bg-danger-soft',
  disputed: 'border-danger bg-danger-soft',
  unverifiable: 'border-warning bg-warning-soft',
};

const BADGE_STYLE: Record<CurrentState | 'loading', string> = {
  loading: 'border-line bg-surface text-fg-muted',
  current: 'border-success bg-surface text-success',
  replaced: 'border-warning bg-surface text-warning',
  withdrawn: 'border-danger bg-surface text-danger',
  disputed: 'border-danger bg-surface text-danger',
  unverifiable: 'border-warning bg-surface text-warning',
};

const STATE_LABEL: Record<CurrentState, string> = {
  current: 'Current',
  replaced: 'Replaced',
  withdrawn: 'Withdrawn',
  disputed: 'Disputed',
  unverifiable: 'Unverifiable',
};

const PRIMARY_LINK =
  'inline-flex min-h-9 items-center justify-center gap-2 rounded-md border border-accent bg-accent px-3 py-1 text-md font-medium text-accent-fg transition-colors duration-(--duration-fast) hover:border-accent-hover hover:bg-accent-hover';

const SECONDARY_LINK =
  'inline-flex min-h-9 items-center justify-center gap-2 rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg transition-colors duration-(--duration-fast) hover:bg-surface-2';

const INLINE_LINK = 'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover';

function noteShortName(loc: Pick<NoteLoc, 'note'>): string {
  return (loc.note.split('/').pop() ?? loc.note).replace(/\.md$/i, '');
}

function citationHint(citations: CitationSummary): string {
  const parts: string[] = [];
  if (citations.sourceCount > 0) {
    parts.push(
      citations.sourceCount === 1
        ? citations.unresolvedSourceCount > 0
          ? '1 source (unavailable)'
          : '1 source'
        : `${String(citations.sourceCount)} sources${citations.unresolvedSourceCount > 0 ? ` (${String(citations.unresolvedSourceCount)} unavailable)` : ''}`,
    );
  }
  if (citations.anchorCount > 0) {
    parts.push(
      citations.anchorCount === 1
        ? citations.driftedAnchorCount > 0
          ? '1 code anchor (drifted)'
          : '1 code anchor'
        : `${String(citations.anchorCount)} code anchors${citations.driftedAnchorCount > 0 ? ` (${String(citations.driftedAnchorCount)} drifted)` : ''}`,
    );
  }
  if (citations.unsourced !== undefined) {
    parts.push('owner statement');
  }
  return parts.length > 0
    ? `Historical citation: ${parts.join(', ')}.`
    : 'No historical citation recorded on this line.';
}

function headlineFor(evaluation: CurrentStateEvaluation): string {
  const scope = evaluation.historical ? `on ${evaluation.day}` : 'today';
  switch (evaluation.state) {
    case 'current':
      return evaluation.historical
        ? `This decision was current on ${evaluation.day}.`
        : 'This decision is current.';
    case 'replaced': {
      const when = evaluation.endedOn ? ` on ${evaluation.endedOn}` : '';
      return `Obsolete decision: replaced${when}. Review before copying this choice.`;
    }
    case 'withdrawn': {
      const when = evaluation.endedOn ? ` on ${evaluation.endedOn}` : '';
      if (evaluation.ambiguous || evaluation.reasons.length > 0) {
        return `Obsolete decision: withdrawn${when}; replacement checks could not be completed ${scope}.`;
      }
      return `Obsolete decision: withdrawn${when} with no active replacement ${scope}.`;
    }
    case 'disputed':
      return `Disputed decision ${scope}: an active contradiction challenges this line. Compare both sides without assuming a winner.`;
    case 'unverifiable':
      if (evaluation.accessDenied) {
        return 'Access to this decision is unavailable under your current permissions.';
      }
      if (evaluation.notYetEffective) {
        return `Not in effect ${scope}: verify the effective date before relying on this line.`;
      }
      return `Current status is unverifiable ${scope}: missing or inaccessible data is not confirmation that this decision holds.`;
  }
}

function SuccessorItem({
  successor,
  index,
  total,
  ambiguous,
  asOf,
  currentNote,
  currentVault,
}: {
  successor: ApplicableSuccessor;
  index: number;
  total: number;
  ambiguous: boolean;
  asOf: string | undefined;
  currentNote: string;
  currentVault: string;
}) {
  const otherNote = successor.loc.note !== currentNote || successor.loc.vault !== currentVault;
  // Never label a branch "Follow applicable successor" when the overall evaluation is
  // ambiguous or the successor itself is not verified current.
  const label =
    total > 1
      ? `Follow branch ${String(index + 1)}`
      : ambiguous
        ? 'Inspect readable branch'
        : 'Inspect successor';
  return (
    <li className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span
          className={`inline-flex items-center rounded-sm border px-2 py-1 font-medium ${BADGE_STYLE[successor.state]}`}
        >
          {STATE_LABEL[successor.state]}
        </span>
        {successor.validFrom ? (
          <span className="text-fg-muted tabular-nums">Effective {successor.validFrom}</span>
        ) : null}
        {successor.hops > 1 ? (
          <span className="text-fg-muted tabular-nums">
            After {String(successor.hops)} replacements
          </span>
        ) : null}
        {otherNote ? (
          <span className="text-fg-muted">
            {noteShortName(successor.loc)} · {successor.loc.vault}
          </span>
        ) : null}
      </div>
      {successor.body ? (
        <p className="min-w-0">
          <LineText text={successor.body} />
        </p>
      ) : null}
      {successor.unverifiableReason ? (
        <p className="text-sm text-fg-muted">{successor.unverifiableReason}</p>
      ) : null}
      {successor.state === 'disputed' && successor.conflicts.length > 0 ? (
        <div className="flex flex-col gap-1 text-sm text-fg-muted">
          <span>This successor is also disputed by:</span>
          <ul className="flex flex-col gap-1" aria-label="Successor conflicts">
            {successor.conflicts.map((conflict) => (
              <li key={`${conflict.loc.vault}/${conflict.loc.note}#${conflict.loc.line_id ?? ''}`}>
                <RouterLink to={inspectLineHref(conflict.loc, asOf)} className={INLINE_LINK}>
                  {conflict.body || `Open conflicting line in ${noteShortName(conflict.loc)}`}
                </RouterLink>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {successor.upcoming.length > 0 ? <UpcomingList items={successor.upcoming} compact /> : null}
      <div>
        <RouterLink to={inspectLineHref(successor.loc, asOf)} className={SECONDARY_LINK}>
          {label}
        </RouterLink>
      </div>
    </li>
  );
}

function ConflictList({
  conflicts,
  asOf,
  currentNote,
  currentVault,
}: {
  conflicts: readonly ReadableLineRef[];
  asOf: string | undefined;
  currentNote: string;
  currentVault: string;
}) {
  if (conflicts.length === 0) return null;
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm font-medium text-fg">
        Active conflicting {conflicts.length === 1 ? 'line' : 'lines'} (no winner selected):
      </p>
      <ul aria-label="Conflicting lines" className="flex flex-col gap-2">
        {conflicts.map((conflict, index) => {
          const otherNote =
            conflict.loc.note !== currentNote || conflict.loc.vault !== currentVault;
          return (
            <li
              key={`${conflict.loc.vault}/${conflict.loc.note}#${conflict.loc.line_id ?? String(index)}`}
              className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3"
            >
              <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted tabular-nums">
                <span className="font-medium text-fg">{conflict.category}</span>
                {conflict.validFrom ? <span>Effective {conflict.validFrom}</span> : null}
                {otherNote ? (
                  <span>
                    {noteShortName(conflict.loc)} · {conflict.loc.vault}
                  </span>
                ) : null}
              </div>
              {conflict.body ? (
                <p className="min-w-0">
                  <LineText text={conflict.body} />
                </p>
              ) : null}
              <div>
                <RouterLink to={inspectLineHref(conflict.loc, asOf)} className={SECONDARY_LINK}>
                  Inspect conflicting line
                  {conflicts.length > 1 ? ` ${String(index + 1)}` : ''}
                </RouterLink>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function UpcomingList({
  items,
  compact = false,
}: {
  items: readonly UpcomingChange[];
  compact?: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <ul
      aria-label="Scheduled future changes"
      className={`flex flex-col gap-1 ${compact ? 'text-sm text-fg-muted' : 'text-sm text-fg'}`}
    >
      {items.map((item, i) => (
        <li
          key={`${item.kind}-${item.effectiveFrom}-${item.target.loc.line_id ?? String(i)}`}
          className="flex flex-wrap items-baseline gap-2"
        >
          <span className="tabular-nums">
            Scheduled {item.kind === 'replacement' ? 'replacement' : 'contradiction'} takes effect
            on {item.effectiveFrom}.
          </span>
          <RouterLink
            to={inspectLineHref(item.target.loc, item.effectiveFrom)}
            className={INLINE_LINK}
          >
            Preview scheduled {item.kind === 'replacement' ? 'replacement' : 'contradiction'}
          </RouterLink>
        </li>
      ))}
    </ul>
  );
}

function RetryVerificationButton({
  error,
  onRetry,
}: {
  error: CurrentStateEvaluation['retryError'];
  onRetry: () => void;
}) {
  const waitId = useId();
  const { wait } = useRetryAfter(error);
  const blocked = wait > 0;
  return (
    <>
      <Button
        variant="secondary"
        aria-disabled={blocked || undefined}
        aria-describedby={blocked ? waitId : undefined}
        onClick={() => {
          if (!blocked) onRetry();
        }}
        className={
          blocked
            ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
            : ''
        }
      >
        Retry verification
      </Button>
      {blocked ? (
        <>
          <span id={waitId} className="sr-only">
            The server asked to wait before retrying verification.
          </span>
          <span aria-hidden="true" className="text-sm text-fg-muted tabular-nums">
            You can retry in {wait === 1 ? '1 second' : `${String(wait)} seconds`}.
          </span>
        </>
      ) : null}
    </>
  );
}

export function CurrentStateBanner({
  line,
  raw,
  asOf,
  hiddenByDate,
  accessDenied = false,
  query,
  onInspectCitation,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
  /** True when the bookmarked line exists in the note, but `asOf` hides it from the list. */
  hiddenByDate: boolean;
  /** True when this line or its vault was already denied in the current session revision. */
  accessDenied?: boolean | undefined;
  query: CurrentStateQuery;
  /** Opens/focuses the historical citation (Evidence section / drawer) while retaining `as_of`. */
  onInspectCitation: () => void;
}) {
  if (accessDenied) {
    return (
      <section
        aria-label="Decision status"
        data-current-state="unverifiable"
        className={`mb-4 flex min-w-0 flex-col gap-3 rounded-lg border p-4 text-md text-fg ${CONTAINER_STYLE.unverifiable}`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            data-status-badge="unverifiable"
            className={`inline-flex items-center rounded-sm border px-2 py-1 text-sm font-medium ${BADGE_STYLE.unverifiable}`}
          >
            {STATE_LABEL.unverifiable}
          </span>
          {asOf ? (
            <span className="text-sm text-fg-muted tabular-nums">As of {asOf.slice(0, 10)}</span>
          ) : null}
        </div>
        <h3 className="text-md font-medium break-words text-fg">
          Access to this decision is unavailable under your current permissions.
        </h3>
        <ul aria-label="Verification notes" className="flex flex-col gap-1 text-sm text-fg-muted">
          <li>Your current access does not include this line, so status cannot be verified.</li>
        </ul>
      </section>
    );
  }

  if (query.status === 'idle') return null;

  const archivedBody = raw === undefined ? undefined : parseLine(raw).body;

  if (query.status === 'loading') {
    return (
      <section
        aria-label="Decision status"
        aria-busy="true"
        data-current-state="loading"
        className={`mb-4 flex min-w-0 flex-col gap-2 rounded-lg border p-4 ${CONTAINER_STYLE.loading}`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center rounded-sm border px-2 py-1 text-sm font-medium ${BADGE_STYLE.loading}`}
          >
            Checking status…
          </span>
          <span className="text-sm text-fg-muted">
            Verifying replacements, effective dates, and contradictions before labeling this line.
          </span>
        </div>
      </section>
    );
  }

  const { evaluation, retry } = query;
  const singleCleanSuccessor =
    evaluation.state === 'replaced' &&
    !evaluation.ambiguous &&
    evaluation.successors.length === 1 &&
    evaluation.successors[0]?.state === 'current'
      ? evaluation.successors[0]
      : undefined;

  const showBranchList =
    evaluation.state === 'replaced' && !singleCleanSuccessor && evaluation.successors.length > 0;

  return (
    <section
      aria-label="Decision status"
      data-current-state={evaluation.state}
      className={`mb-4 flex min-w-0 flex-col gap-3 rounded-lg border p-4 text-md text-fg ${CONTAINER_STYLE[evaluation.state]}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          data-status-badge={evaluation.state}
          className={`inline-flex items-center rounded-sm border px-2 py-1 text-sm font-medium ${BADGE_STYLE[evaluation.state]}`}
        >
          {STATE_LABEL[evaluation.state]}
        </span>
        {evaluation.historical ? (
          <span className="text-sm text-fg-muted tabular-nums">As of {evaluation.day}</span>
        ) : null}
        {evaluation.ambiguous && evaluation.state === 'replaced' ? (
          <span className="text-sm font-medium text-warning">Multiple or incomplete branches</span>
        ) : null}
      </div>

      <h3 className="text-md font-medium break-words text-fg">{headlineFor(evaluation)}</h3>

      {!evaluation.accessDenied && hiddenByDate && archivedBody ? (
        <div className="rounded-md border border-line bg-surface p-3">
          <p className="mb-1 text-sm text-fg-muted">Bookmarked line (retained for context):</p>
          <p className="min-w-0">
            <LineText text={archivedBody} struck={evaluation.state === 'replaced'} />
          </p>
        </div>
      ) : null}

      {singleCleanSuccessor ? (
        <div className="flex flex-col gap-1 rounded-md border border-line bg-surface p-3">
          <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted tabular-nums">
            <span className="font-medium text-fg">Applicable successor</span>
            {singleCleanSuccessor.validFrom ? (
              <span>Effective {singleCleanSuccessor.validFrom}</span>
            ) : null}
            {singleCleanSuccessor.hops > 1 ? (
              <span>After {String(singleCleanSuccessor.hops)} replacements</span>
            ) : null}
            {singleCleanSuccessor.loc.note !== line.loc.note ||
            singleCleanSuccessor.loc.vault !== line.loc.vault ? (
              <span>
                {noteShortName(singleCleanSuccessor.loc)} · {singleCleanSuccessor.loc.vault}
              </span>
            ) : null}
          </div>
          {singleCleanSuccessor.body ? (
            <p className="min-w-0">
              <LineText text={singleCleanSuccessor.body} />
            </p>
          ) : null}
          {singleCleanSuccessor.upcoming.length > 0 ? (
            <UpcomingList items={singleCleanSuccessor.upcoming} compact />
          ) : null}
        </div>
      ) : null}

      {showBranchList ? (
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium text-fg">
            {evaluation.successors.length > 1
              ? 'Branched successors (no single winner selected):'
              : evaluation.ambiguous
                ? 'Readable successor (verification incomplete or branches withheld):'
                : 'Successor requires review:'}
          </p>
          <ul aria-label="Successor branches" className="flex flex-col gap-2">
            {evaluation.successors.map((successor, index) => (
              <SuccessorItem
                key={`${successor.loc.vault}/${successor.loc.note}#${successor.loc.line_id ?? String(index)}`}
                successor={successor}
                index={index}
                total={evaluation.successors.length}
                ambiguous={evaluation.ambiguous}
                asOf={asOf}
                currentNote={line.loc.note}
                currentVault={line.loc.vault}
              />
            ))}
          </ul>
        </div>
      ) : null}

      <ConflictList
        conflicts={evaluation.conflicts}
        asOf={asOf}
        currentNote={line.loc.note}
        currentVault={line.loc.vault}
      />

      {evaluation.reasons.length > 0 ? (
        <ul aria-label="Verification notes" className="flex flex-col gap-1 text-sm text-fg-muted">
          {evaluation.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}

      <UpcomingList items={evaluation.upcoming} />

      {evaluation.accessDenied ? null : (
        <p className="text-sm text-fg-muted">{citationHint(evaluation.citations)}</p>
      )}

      {evaluation.accessDenied && !evaluation.retryable ? null : (
        <div className="flex flex-wrap items-center gap-2">
          {!evaluation.accessDenied && singleCleanSuccessor ? (
            <RouterLink
              to={inspectLineHref(singleCleanSuccessor.loc, asOf)}
              className={PRIMARY_LINK}
            >
              Follow applicable successor
            </RouterLink>
          ) : null}
          {!evaluation.accessDenied ? (
            <Button variant="secondary" onClick={onInspectCitation}>
              Inspect historical citation
            </Button>
          ) : null}
          {evaluation.retryable ? (
            <RetryVerificationButton error={evaluation.retryError} onRetry={retry} />
          ) : null}
        </div>
      )}
    </section>
  );
}

/**
 * The banner for a bookmarked line the note does not list. Below 1100px the lineage panel
 * that says so is a closed drawer, so without this the page would say nothing about the
 * line the address names. It keeps apart a note read to its end, where the line is
 * unavailable, from a reading still incomplete, where the line may yet be found.
 */
export function MissingLineBanner({
  lineId,
  asOf,
  complete,
}: {
  lineId: string;
  asOf: string | undefined;
  /** The note is read to its end, with no read failed, paused or still under way. */
  complete: boolean;
}) {
  return (
    <section
      aria-label="Decision status"
      data-current-state="unverifiable"
      data-bookmark={complete ? 'unavailable' : 'incomplete'}
      className={`mb-4 flex min-w-0 flex-col gap-3 rounded-lg border p-4 text-md text-fg ${CONTAINER_STYLE.unverifiable}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          data-status-badge="unverifiable"
          className={`inline-flex items-center rounded-sm border px-2 py-1 text-sm font-medium ${BADGE_STYLE.unverifiable}`}
        >
          {STATE_LABEL.unverifiable}
        </span>
        {asOf ? (
          <span className="text-sm text-fg-muted tabular-nums">As of {asOf.slice(0, 10)}</span>
        ) : null}
      </div>
      <h3 className="text-md font-medium break-words text-fg">
        {complete
          ? 'The bookmarked line is unavailable, so its status cannot be verified.'
          : 'The bookmarked line is not in what is read of this note so far.'}
      </h3>
      <p className="text-sm break-words text-fg-muted">
        {complete ? (
          <>
            Line <span className="font-mono">{lineId}</span> is not in this note. It may have been
            removed, or it may be outside your current access.
          </>
        ) : (
          <>
            Line <span className="font-mono">{lineId}</span> may be further down: the note is not
            read to its end, so this does not say the line is gone.
          </>
        )}
      </p>
    </section>
  );
}
