import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import { isCaseHandle, type CaseListIncompleteReason, type CaseListItem } from '../api/cases';
import { ApiError } from '../api/client';
import type { LinksArgs, LinksResult, NoteLoc } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { useKeyboard } from '../keyboard/context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { inspectHref, inspectLineHref, lineBody, rawLine, textPlace } from '../provenance';
import { CaseDecisionReview } from './CaseDecisionReview';
import { findMatchingCase } from './caseReview';
import { DEPTH, dependents, LIMIT, MAX_PAGES, nextCursor, type Dependent } from './impact';
import {
  dependentStatus,
  summarizeProgress,
  useImpactProgress,
  type DependentStatus,
  type InspectedMap,
} from './impactProgress';
import { INDEX_POLL_MS, INDEX_WAIT_MS } from './indexed';

const LINK = 'font-medium text-accent underline underline-offset-2';
const BADGE = 'inline-flex h-6 items-center rounded-sm border px-2 text-xs tracking-wide uppercase';

const STATUS_BADGE: Record<DependentStatus, { label: string; tone: string }> = {
  inspected: { label: 'Inspected', tone: 'border-success bg-success-soft text-success' },
  reopened: { label: 'Reopened · changed', tone: 'border-warning bg-warning-soft text-warning' },
  pending: { label: 'Unresolved', tone: 'border-line bg-surface-2 text-fg-muted' },
};

function dependentLabel(row: Dependent): string {
  const from = row.path[0]?.from;
  if (!from) return 'dependent';
  if (from.line_id) return `${from.note}, line ${from.line_id}`;
  if (from.lines) {
    const [start, end] = from.lines;
    return start === end
      ? `${from.note}, line ${String(start)}`
      : `${from.note}, lines ${String(start)}-${String(end)}`;
  }
  return from.note;
}

function impactSearch(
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

function uniqueLocs(locs: readonly NoteLoc[]): NoteLoc[] {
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

function Group({
  title,
  rows,
  source,
  inspected,
  onToggle,
}: {
  title: string;
  rows: Dependent[];
  source: NoteLoc;
  inspected: InspectedMap;
  onToggle: (row: Dependent, checked: boolean) => void;
}) {
  if (!rows.length) return null;
  return (
    <div>
      <h3 className="mb-2 font-semibold">
        {title} ({rows.length})
      </h3>
      <ul className="flex flex-col gap-2">
        {rows.map((row) => {
          const status = dependentStatus(inspected, row.key, row.revision);
          const badge = STATUS_BADGE[status];
          const label = dependentLabel(row);
          return (
            <li
              key={row.key}
              data-dependent-row={row.key}
              className="rounded-md border border-line p-3"
            >
              <p>{row.text ? lineBody(row.text) || row.text : 'Line text unavailable.'}</p>
              <p className="mt-1 text-sm text-fg-muted">
                {row.path.map(({ from, relation }) => (
                  <Fragment
                    key={`${from.vault}\n${from.note}\n${from.line_id ?? from.lines?.join('-') ?? ''}\n${relation}`}
                  >
                    <Link
                      className={LINK}
                      to={inspectHref({ ...from, line: from.line_id, at: textPlace(from) })}
                    >
                      {from.note}
                    </Link>{' '}
                    {relation === 'src' ? 'cites' : relation}{' '}
                  </Fragment>
                ))}
                <Link className={LINK} to={inspectLineHref(source)}>
                  {source.note}
                </Link>
              </p>
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`${BADGE} ${badge.tone}`}>{badge.label}</span>
                  {row.path.length === DEPTH ? (
                    <span className="text-xs text-fg-muted">
                      The search stopped at the depth limit. Deeper dependents remain unchecked.
                    </span>
                  ) : null}
                </div>
                <Button
                  variant={status === 'inspected' ? 'ghost' : 'secondary'}
                  data-dependent-toggle={row.key}
                  aria-label={`${status === 'inspected' ? 'Mark unresolved' : 'Mark inspected'}: ${label}`}
                  onClick={() => onToggle(row, status !== 'inspected')}
                >
                  {status === 'inspected' ? 'Mark unresolved' : 'Mark inspected'}
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Paths({
  source,
  line,
  corrected,
  sourceShortened,
  superseded,
  recheck,
  onContinued,
}: {
  source: NoteLoc;
  line: string;
  corrected: string;
  sourceShortened: boolean;
  superseded: boolean;
  recheck: (expired: boolean) => void;
  onContinued: () => void;
}) {
  const api = useApi();
  const session = useReadySession();
  const { overlayOpen } = useKeyboard();
  const { inspected, kept, removed, setInspected, clear } = useImpactProgress(session, {
    project: source.vault,
    note: source.note,
    line,
    correction: corrected,
  });
  const args: LinksArgs = {
    vault: source.vault,
    note: source.note,
    direction: 'in',
    kind: ['relation'],
    depth: DEPTH,
    limit: LIMIT,
    verbosity: 'detailed',
  };
  const { data, loading, error, reload } = useToolQuery('links', args);
  const [extra, setExtra] = useState<LinksResult[]>([]);
  const [pending, setPending] = useState<AbortController | null>(null);
  const [failed, setFailed] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const summary = useRef<HTMLParagraphElement>(null);
  const progressStatus = useRef<HTMLParagraphElement>(null);
  const pendingFocus = useRef<
    | { kind: 'summary' }
    | { kind: 'toggle'; key: string }
    | { kind: 'link'; key: string; href: string | null }
    | null
  >(null);
  useLayoutEffect(() => {
    const target = pendingFocus.current;
    pendingFocus.current = null;
    if (!target) return;
    if (target.kind === 'summary') {
      summary.current?.focus();
      return;
    }
    const root = container.current;
    if (!root) return;
    const findRow = () =>
      Array.from(root.querySelectorAll<HTMLElement>('[data-dependent-row]')).find(
        (el) => el.dataset['dependentRow'] === target.key,
      );
    const findToggle = () =>
      Array.from(root.querySelectorAll<HTMLButtonElement>('[data-dependent-toggle]')).find(
        (el) => el.dataset['dependentToggle'] === target.key,
      );
    if (target.kind === 'toggle') {
      const toggleEl = findToggle();
      if (toggleEl) toggleEl.focus();
      else summary.current?.focus();
      return;
    }
    // Preserve link focus only if the active anchor still points to the same destination.
    const active = document.activeElement;
    if (
      active instanceof HTMLAnchorElement &&
      root.contains(active) &&
      active.getAttribute('href') === target.href
    ) {
      return;
    }
    const rowEl = findRow();
    const linkEl = rowEl
      ? Array.from(rowEl.querySelectorAll<HTMLAnchorElement>('a')).find(
          (a) => a.getAttribute('href') === target.href,
        )
      : undefined;
    (linkEl ?? findToggle() ?? summary.current)?.focus();
  }, [extra]);
  useEffect(() => () => pending?.abort(), [pending]);
  const cancel = useCallback(() => {
    pending?.abort();
    setPending(null);
    button.current?.focus();
  }, [pending]);
  // Tab can leave the results while a page loads. Escape still cancels
  // that request unless a dialog or another control owns the key.
  useEffect(() => {
    if (!pending || overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== 'Escape') return;
      event.preventDefault();
      cancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pending, overlayOpen, cancel]);
  if (loading) return <p role="status">Checking incoming links…</p>;
  if (error || !data)
    return (
      <p role="alert">
        Incoming links unavailable. <Button onClick={reload}>Try again</Button>
      </p>
    );
  const pages = [data, ...extra];
  const { rows, incomplete, changed } = dependents(source, corrected, pages);
  const cursor = changed ? undefined : nextCursor(pages);
  const progress = summarizeProgress(rows, inspected);
  const hasUnreadPages = pages.at(-1)?.more === true;
  const unresolvedScope = incomplete || sourceShortened || superseded;
  const loadMore = async () => {
    if (!cursor || pending) return;
    const request = new AbortController();
    setPending(request);
    setFailed(false);
    try {
      const page = await api.call('links', { ...args, cursor }, { signal: request.signal });
      if (request.signal.aborted) return;
      const active = document.activeElement;
      if (button.current === active) {
        pendingFocus.current = { kind: 'summary' };
      } else if (active instanceof HTMLElement && container.current?.contains(active)) {
        const toggleKey = active.dataset['dependentToggle'];
        const rowKey = active.closest<HTMLElement>('[data-dependent-row]')?.dataset['dependentRow'];
        if (toggleKey) pendingFocus.current = { kind: 'toggle', key: toggleKey };
        else if (rowKey && active instanceof HTMLAnchorElement)
          pendingFocus.current = { kind: 'link', key: rowKey, href: active.getAttribute('href') };
      }
      setExtra([...extra, page]);
      onContinued();
    } catch (failure) {
      if (request.signal.aborted) return;
      if (
        failure instanceof ApiError &&
        ['cursor_expired', 'not_found', 'refused', 'stale_checksum'].includes(failure.code)
      ) {
        recheck(true);
        return;
      }
      setFailed(true);
    } finally {
      if (!request.signal.aborted) setPending(null);
    }
  };
  const showProgressBar = rows.length > 0 || progress.savedTotal > 0 || !kept;
  return (
    <div ref={container} className="flex flex-col gap-4">
      <div className="text-sm text-fg-muted">
        <p>
          Links can point to the whole note or to lines since replaced. A mention alone does not
          show reliance. No dependent records were changed.
        </p>
        <p ref={summary} tabIndex={-1} role="status">
          Pages checked in {source.vault}: {pages.length} of up to {MAX_PAGES}. Each page covers up
          to {LIMIT} incoming links within {DEPTH} hops. Records only served together are excluded.
        </p>
      </div>
      {incomplete ? (
        <div className="flex flex-col gap-2">
          <p role="status" className="text-sm text-warning">
            Incomplete results.{' '}
            {changed
              ? 'A note changed. Check again to start over.'
              : pending
                ? 'Checking more links… Press Escape to cancel.'
                : cursor
                  ? 'Load more links to look for other dependents. Open a note in a path to inspect it.'
                  : pages.at(-1)?.more && pages.length === MAX_PAGES
                    ? 'Page limit reached. More links remain unchecked.'
                    : 'Some paths were unavailable or reached the search limits.'}
          </p>
          {failed ? <p role="alert">The next page was unavailable. Try loading it again.</p> : null}
          <div className="flex flex-wrap gap-2">
            {cursor ? (
              <Button ref={button} onClick={pending ? cancel : () => void loadMore()}>
                {pending ? 'Cancel' : 'Load more links'}
              </Button>
            ) : null}
            {!pending ? <Button onClick={() => recheck(false)}>Check again</Button> : null}
          </div>
        </div>
      ) : null}
      {showProgressBar ? (
        <div className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p ref={progressStatus} tabIndex={-1} role="status" className="text-fg">
              {rows.length > 0 ? (
                <>
                  Your progress in this browser — {progress.inspected} of {progress.total} loaded{' '}
                  {progress.total === 1 ? 'dependent' : 'dependents'} inspected.
                  {progress.remaining > 0 ? ` ${String(progress.remaining)} remaining.` : ''}
                  {progress.reopened > 0
                    ? ` ${String(progress.reopened)} changed since last check and reopened.`
                    : ''}
                  {hasUnreadPages
                    ? ' Unread pages remain unresolved.'
                    : incomplete
                      ? ' Unchecked paths remain unresolved.'
                      : sourceShortened
                        ? ' A shortened source note leaves some dependents unconfirmed.'
                        : superseded
                          ? ' Check the newer correction that replaced this one.'
                          : progress.remaining === 0 && !unresolvedScope
                            ? ' All visible dependents inspected (graph decisions unchanged).'
                            : ''}
                  {progress.savedOutsideLoaded > 0
                    ? ` ${String(progress.savedOutsideLoaded)} saved ${
                        progress.savedOutsideLoaded === 1 ? 'check' : 'checks'
                      } not in the loaded pages.`
                    : ''}
                </>
              ) : progress.savedTotal > 0 ? (
                changed ? (
                  <>
                    Your progress in this browser — {progress.savedTotal} saved{' '}
                    {progress.savedTotal === 1 ? 'check' : 'checks'} kept until results reload. A
                    note changed. Check again to see current dependents.
                  </>
                ) : incomplete ? (
                  <>
                    Your progress in this browser — {progress.savedTotal} saved{' '}
                    {progress.savedTotal === 1 ? 'check' : 'checks'} not in the loaded pages. Unread
                    pages or unchecked paths remain unresolved.
                  </>
                ) : sourceShortened ? (
                  <>
                    Your progress in this browser — {progress.savedTotal} saved{' '}
                    {progress.savedTotal === 1 ? 'check' : 'checks'} not in the loaded pages. The
                    source note was shortened, so coverage is unconfirmed.
                  </>
                ) : (
                  <>
                    Your progress in this browser — {progress.savedTotal} saved{' '}
                    {progress.savedTotal === 1 ? 'check does' : 'checks do'} not match any current
                    visible dependent.
                  </>
                )
              ) : null}
            </p>
            {progress.savedTotal > 0 && !pending ? (
              <Button
                variant="ghost"
                onClick={() => {
                  clear(inspected);
                  if (rows.length > 0) progressStatus.current?.focus();
                  else summary.current?.focus();
                }}
              >
                Clear progress
              </Button>
            ) : null}
          </div>
          {!removed ? (
            <p role="alert">
              Not removed. Your saved checks cannot be read right now, so what you marked stays. Try
              again once they can be read.
            </p>
          ) : null}
          {!kept ? (
            <p role="status" className="text-warning">
              Browser storage is unavailable for some changes. Check your progress again after
              reloading.
            </p>
          ) : null}
        </div>
      ) : null}
      {rows.length ? (
        <>
          <Group
            title="Direct"
            rows={rows.filter((row) => row.path.length === 1)}
            source={source}
            inspected={inspected}
            onToggle={(row, checked) => setInspected(row.key, row.revision, checked)}
          />
          <Group
            title="Indirect"
            rows={rows.filter((row) => row.path.length > 1)}
            source={source}
            inspected={inspected}
            onToggle={(row, checked) => setInspected(row.key, row.revision, checked)}
          />
        </>
      ) : incomplete ? null : sourceShortened ? (
        <p role="status" className="text-sm text-warning">
          Matching links could not be confirmed because the source note was shortened.
        </p>
      ) : (
        <p>No matching links found in the visible results.</p>
      )}
    </div>
  );
}

// A shared URL carries only the location and two ids (or an explicit case event id).
// Re-establish both the person's access and the replacement relationship before following any links.
export function CorrectionImpact() {
  const session = useReadySession();
  const [params] = useSearchParams();
  return (
    <VerifiedImpact
      key={JSON.stringify([
        session.mode,
        session.caller,
        session.vaults,
        params.get('vault'),
        params.get('note'),
        params.get('line'),
        params.get('correction'),
        params.get('event'),
      ])}
    />
  );
}

const MAX_CASE_LOOKUP_PAGES = 20;

type CaseLookup =
  | { status: 'idle' }
  | { status: 'loading' }
  | {
      status: 'matched';
      event: string;
      listIncomplete?: readonly CaseListIncompleteReason[];
      listGap?: string;
    }
  | {
      status: 'none';
      listIncomplete?: readonly CaseListIncompleteReason[];
      listGap?: string;
      lookupTruncated?: boolean;
    }
  | { status: 'error'; message: string };

function VerifiedImpact() {
  const api = useApi();
  const [params, setParams] = useSearchParams();
  const session = useReadySession();
  const vault = params.get('vault');
  const note = params.get('note');
  const line = params.get('line');
  const correction = params.get('correction');
  const eventParam = params.get('event');
  const hasExplicitEvent = eventParam !== null;
  const readable = vault && session.vaults.read.includes(vault) && note && line && correction;
  const [restarted, setRestarted] = useState(false);
  const [caseAttempt, setCaseAttempt] = useState(0);
  const [caseLookup, setCaseLookup] = useState<CaseLookup>(() =>
    !hasExplicitEvent && readable && api.cases ? { status: 'loading' } : { status: 'idle' },
  );
  const { data, loading, reload, refresh } = useToolQuery(
    'read',
    readable ? { vault, note, verbosity: 'detailed', max_lines: 2000 } : null,
  );
  useMemoryRefresh(() => {
    if (!loading) setRestarted(false);
    refresh();
  });

  // Discover a captured revision case matching (vault, note, line, correction)
  // when authorized to read /api/cases. 404 means capture is off or caller has no
  // case read grant, so live links remain the fallback.
  useEffect(() => {
    if (hasExplicitEvent || !readable || !api.cases) return;
    const casesApi = api.cases;
    const controller = new AbortController();
    void (async () => {
      try {
        let cursor: string | undefined;
        let listIncomplete: readonly CaseListIncompleteReason[] | undefined;
        let listGap: string | undefined;
        let matched: CaseListItem | undefined;
        let lookupTruncated = false;
        for (let i = 0; i < MAX_CASE_LOOKUP_PAGES; i++) {
          const page = await casesApi.listCases(cursor ? { cursor, limit: 50 } : { limit: 50 }, {
            signal: controller.signal,
          });
          if (controller.signal.aborted) return;
          if (!page.complete) {
            listIncomplete = page.incomplete_reasons;
            listGap = page.gap;
          }
          const found = findMatchingCase(page.cases, { vault, note, line, correction });
          if (found && (!matched || found.commit > matched.commit)) matched = found;
          if (!page.more || !page.cursor) break;
          if (i === MAX_CASE_LOOKUP_PAGES - 1) {
            lookupTruncated = true;
            break;
          }
          cursor = page.cursor;
        }
        if (controller.signal.aborted) return;
        if (matched) {
          setCaseLookup({
            status: 'matched',
            event: matched.event,
            ...(listIncomplete ? { listIncomplete } : {}),
            ...(listGap ? { listGap } : {}),
          });
        } else {
          setCaseLookup({
            status: 'none',
            ...(listIncomplete ? { listIncomplete } : {}),
            ...(listGap ? { listGap } : {}),
            ...(lookupTruncated ? { lookupTruncated: true } : {}),
          });
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.code === 'not_found') {
          setCaseLookup({ status: 'none' });
          return;
        }
        setCaseLookup({
          status: 'error',
          message:
            err instanceof ApiError ? err.message : 'Captured revision cases could not be checked.',
        });
      }
    })();
    return () => {
      controller.abort();
    };
  }, [api.cases, caseAttempt, correction, hasExplicitEvent, line, note, readable, vault]);

  const sameNote = (loc: NoteLoc) => loc.vault === vault && loc.note === note && !loc.cut;
  const isReadableLoc = (loc: NoteLoc) => !loc.cut && session.vaults.read.includes(loc.vault);
  const original = data?.lines?.find((l) => sameNote(l.loc) && l.loc.line_id === line);
  const changed = data?.lines?.find((l) => sameNote(l.loc) && l.loc.line_id === correction);
  const verified = original?.superseded_by?.some((by) => sameNote(by) && by.line_id === correction);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);
  // The append can arrive before the index has its superseded_by pointer.
  const [attempt, setAttempt] = useState(0);
  const waiting =
    !hasExplicitEvent &&
    caseLookup.status !== 'matched' &&
    data &&
    !verified &&
    attempt * INDEX_POLL_MS < INDEX_WAIT_MS;
  useEffect(() => {
    if (loading || !waiting) return;
    const id = window.setTimeout(() => {
      setAttempt((n) => n + 1);
      reload();
    }, INDEX_POLL_MS);
    return () => {
      window.clearTimeout(id);
    };
  }, [loading, reload, waiting]);

  const locIdentity = (loc: NoteLoc) =>
    JSON.stringify([loc.vault, loc.note, loc.line_id ?? loc.lines ?? null]);
  const readablePointer = (loc: NoteLoc) =>
    isReadableLoc(loc) && !(sameNote(loc) && loc.line_id === correction);
  const hasCutReadableReplacement = [
    ...(changed?.superseded_by ?? []),
    ...(original?.superseded_by ?? []),
  ].some((by) => by.cut && session.vaults.read.includes(by.vault));
  const directLinks = uniqueLocs((changed?.superseded_by ?? []).filter(readablePointer));
  const directIds = new Set(directLinks.map(locIdentity));
  const otherLinks = uniqueLocs(
    (original?.superseded_by ?? []).filter(
      (by) => readablePointer(by) && !directIds.has(locIdentity(by)),
    ),
  );
  const superseded = directLinks.length > 0;
  const sourceShortened = Boolean(
    data &&
    original &&
    changed &&
    (data.cut || data.truncated || original.cut || changed.cut || hasCutReadableReplacement),
  );

  const activeCaseEvent =
    hasExplicitEvent && isCaseHandle(eventParam)
      ? eventParam
      : caseLookup.status === 'matched'
        ? caseLookup.event
        : null;

  const replacementNotices = (
    <>
      {superseded ? (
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
          {directLinks.length > 0 && vault && note && correction ? (
            <div className="flex flex-wrap gap-3">
              {directLinks.map((by) =>
                sameNote(by) && by.line_id ? (
                  <Link
                    key={`${by.vault}\n${by.note}\n${by.line_id}`}
                    className={LINK}
                    to={{
                      search: impactSearch(params, {
                        vault,
                        note,
                        line: correction,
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
          ) : null}
        </div>
      ) : null}
      {otherLinks.length > 0 && vault && note && line ? (
        <div
          role="status"
          className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 text-sm text-fg"
        >
          <p>
            Another replacement exists for the original line. Personal progress is tracked
            separately for each correction.
          </p>
          <div className="flex flex-wrap gap-3">
            {otherLinks.map((by) =>
              sameNote(by) && by.line_id ? (
                <Link
                  key={`${by.vault}\n${by.note}\n${by.line_id}`}
                  className={LINK}
                  to={{
                    search: impactSearch(params, {
                      vault,
                      note,
                      line,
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
    </>
  );

  return (
    <section
      aria-labelledby="impact-title"
      className="mb-6 flex flex-col gap-4 rounded-lg border border-line bg-surface p-4 wrap-anywhere shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="impact-title" tabIndex={-1} ref={heading} className="text-lg font-semibold">
          What needs review?
        </h2>
        <Button
          variant="ghost"
          onClick={() => {
            const kind = params.get('kind');
            setParams(kind ? { kind } : {});
          }}
        >
          Close
        </Button>
      </div>
      {hasExplicitEvent ? (
        !isCaseHandle(eventParam) ? (
          <p role="alert" className="text-sm text-danger">
            The revision case identifier in this link is invalid.
          </p>
        ) : !api.cases ? (
          <p role="status" className="text-sm text-fg-muted">
            Revision cases are unavailable in this session.
          </p>
        ) : (
          <>
            {replacementNotices}
            <CaseDecisionReview event={eventParam} showReplacementWarnings={!readable} />
          </>
        )
      ) : activeCaseEvent ? (
        <>
          {replacementNotices}
          <CaseDecisionReview
            event={activeCaseEvent}
            showReplacementWarnings={!readable}
            {...(caseLookup.status === 'matched' && caseLookup.listIncomplete
              ? { listIncomplete: caseLookup.listIncomplete }
              : {})}
            {...(caseLookup.status === 'matched' && caseLookup.listGap
              ? { listGap: caseLookup.listGap }
              : {})}
          />
        </>
      ) : (
        <>
          {caseLookup.status === 'error' ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-danger bg-danger-soft p-3 text-sm text-danger"
            >
              <p>
                Captured decision review cases could not be checked: {caseLookup.message} Showing
                live incoming links below.
              </p>
              <Button
                variant="secondary"
                onClick={() => {
                  setCaseLookup({ status: 'loading' });
                  setCaseAttempt((n) => n + 1);
                }}
              >
                Retry case check
              </Button>
            </div>
          ) : null}
          {caseLookup.status === 'none' && caseLookup.listIncomplete ? (
            <p
              role="status"
              className="rounded-md border border-warning bg-warning-soft p-3 text-sm text-warning"
            >
              Revision case store history is incomplete ({caseLookup.listIncomplete.join(', ')})
              {caseLookup.listGap ? ` — ${caseLookup.listGap}` : ''}. No captured case matched this
              correction; showing live incoming links below.
            </p>
          ) : null}
          {caseLookup.status === 'none' && caseLookup.lookupTruncated ? (
            <p
              role="status"
              className="rounded-md border border-warning bg-warning-soft p-3 text-sm text-warning"
            >
              Automatic case lookup stopped at {String(MAX_CASE_LOOKUP_PAGES)} pages and more active
              revision cases remain. Open the captured case from Decision review cases or its event
              URL; showing live incoming links below.
            </p>
          ) : null}
          {restarted ? (
            <p role="status">The previous links were unavailable. The check started over.</p>
          ) : null}
          {loading || waiting || caseLookup.status === 'loading' ? (
            <p role="status">Checking the correction…</p>
          ) : data && original && changed && verified && vault && note && line && correction ? (
            <>
              {superseded ? (
                <div
                  role="status"
                  className="flex flex-col gap-2 rounded-md border border-warning bg-warning-soft p-3 text-sm text-fg"
                >
                  <p className="font-medium text-warning">
                    This correction was replaced by a newer correction.
                  </p>
                  <p>
                    Personal progress from this correction does not carry over. Check the
                    replacement correction to review dependents against the latest decision.
                  </p>
                  {directLinks.length > 0 ? (
                    <div className="flex flex-wrap gap-3">
                      {directLinks.map((by) =>
                        sameNote(by) && by.line_id ? (
                          <Link
                            key={`${by.vault}\n${by.note}\n${by.line_id}`}
                            className={LINK}
                            to={{
                              search: impactSearch(params, {
                                vault,
                                note,
                                line: correction,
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
                  ) : null}
                </div>
              ) : null}
              {otherLinks.length > 0 ? (
                <div
                  role="status"
                  className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 text-sm text-fg"
                >
                  <p>
                    Another replacement exists for the original line. Personal progress is tracked
                    separately for each correction.
                  </p>
                  {otherLinks.length > 0 ? (
                    <div className="flex flex-wrap gap-3">
                      {otherLinks.map((by) =>
                        sameNote(by) && by.line_id ? (
                          <Link
                            key={`${by.vault}\n${by.note}\n${by.line_id}`}
                            className={LINK}
                            to={{
                              search: impactSearch(params, {
                                vault,
                                note,
                                line,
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
                  ) : null}
                </div>
              ) : null}
              <div className="grid gap-3 md:grid-cols-2">
                {(
                  [
                    ['Original', original],
                    ['Corrected', changed],
                  ] as const
                ).map(([label, entry]) => {
                  const text = rawLine(data, entry);
                  return (
                    <div key={label} className="rounded-md bg-surface-2 p-3">
                      <Link className={LINK} to={inspectLineHref(entry.loc)}>
                        {label}
                      </Link>
                      <span className="ml-2 text-sm text-fg-muted">{entry.loc.note}</span>
                      <p className="mt-1">
                        {text ? lineBody(text) || text : 'Line text unavailable.'}
                      </p>
                    </div>
                  );
                })}
              </div>
              {sourceShortened ? <p role="status">The source note was shortened.</p> : null}
              <Paths
                key={original.loc.checksum}
                source={original.loc}
                line={line}
                corrected={correction}
                sourceShortened={sourceShortened}
                superseded={superseded}
                onContinued={() => setRestarted(false)}
                recheck={(expired) => {
                  if (heading.current?.closest('section')?.contains(document.activeElement))
                    heading.current.focus();
                  setRestarted(expired);
                  reload();
                }}
              />
            </>
          ) : (
            <p role="status">
              The correction could not be verified. The note may be unavailable, incomplete or still
              being indexed. {readable ? <Button onClick={reload}>Try again</Button> : null}
            </p>
          )}
        </>
      )}
    </section>
  );
}
