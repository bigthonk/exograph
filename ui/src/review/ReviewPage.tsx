// The Review Inbox (design spec 8.5, wireframe 13.7): the triage queue of defects,
// drifted code:// anchors and unreviewed inferences in the vaults the caller reads.
// Each item shows the line, the reason, and Open; Endorse and the replacement action
// (Supersede on an #inferred or #hunch line, Correct otherwise) are offered only when
// the vault is writable. A write leaves the item in place, marked, until the index
// catches up (spec 8.4): the queue is read again once a second for up to 15 seconds.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { ReviewItem, ReviewKind } from '../api/generated';
import { useApi, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { InboxIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState, ErrorState, LoadingState } from '../components/states';
import { useKeptRow } from '../components/useKeptRow';
import { usePagedList } from '../components/usePagedList';
import { canWriteTo } from '../compose/access';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import {
  CategoryTag,
  DriftChip,
  LineText,
  PendingMark,
  ProvenanceChip,
  inspectHref,
  parseLine,
  replacementAction,
  type DriftState,
} from '../provenance';
import {
  KIND_WORDS,
  PAGE,
  REVIEW_CHANGED,
  REVIEW_KINDS,
  isReviewKind,
  itemKey,
  reviewPages,
  useReviewCounts,
} from './data';
import { INDEX_POLL_MS, INDEX_WAIT_MS, isIndexed, type IndexCheck } from './indexed';
import { TriageDialog, type TriageKind } from './TriageDialog';
import { CaseList } from './CaseList';
import { CorrectionImpact } from './CorrectionImpact';

export { INDEX_POLL_MS, INDEX_WAIT_MS };

interface Pending {
  label: string;
  at: number;
  stalled: boolean;
  /** What the index must show before the mark clears. */
  check: IndexCheck;
}

const DRIFTS: readonly string[] = ['changed', 'gone', 'unresolved', 'none'];

const BADGE: Record<ReviewKind, string> = {
  defect: 'border-warning bg-warning-soft text-warning',
  drift: 'border-line bg-surface-2 text-fg',
  inference: 'border-line bg-surface-2 text-prov-inferred',
};

function noteName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}

function KindFilter({
  kind,
  counts,
}: {
  kind: ReviewKind | undefined;
  counts: Partial<Record<ReviewKind, number>>;
}) {
  const known = REVIEW_KINDS.every((k) => counts[k] !== undefined);
  const all = REVIEW_KINDS.reduce((n, k) => n + (counts[k] ?? 0), 0);
  const entries: Array<{ to: string; label: string; count: number | undefined; current: boolean }> =
    [
      { to: '/review', label: 'All', count: known ? all : undefined, current: kind === undefined },
      ...REVIEW_KINDS.map((k) => ({
        to: `/review?kind=${k}`,
        label: KIND_WORDS[k].many,
        count: counts[k],
        current: kind === k,
      })),
    ];
  return (
    <nav aria-label="Review queues" className="mb-4 flex flex-wrap gap-2">
      {entries.map((e) => (
        <Link
          key={e.to}
          to={e.to}
          aria-current={e.current ? 'page' : undefined}
          className={`inline-flex min-h-8 items-center gap-2 rounded-md border px-3 text-sm transition-colors duration-(--duration-fast) ${
            e.current
              ? 'border-accent bg-accent-soft font-semibold text-accent-soft-fg'
              : 'border-line-control bg-surface text-fg hover:bg-surface-2'
          }`}
        >
          {e.label}
          {e.count !== undefined ? ' ' : null}
          {e.count !== undefined ? (
            <span className={`tabular-nums ${e.current ? '' : 'text-fg-muted'}`}>{e.count}</span>
          ) : null}
        </Link>
      ))}
    </nav>
  );
}

function ItemCard({
  item,
  index,
  active,
  writable,
  pending,
  linkRef,
  onFocus,
  onTriage,
  onRetry,
}: {
  item: ReviewItem;
  index: number;
  active: boolean;
  writable: boolean;
  pending: Pending | undefined;
  linkRef: (el: HTMLAnchorElement | null) => void;
  onFocus: () => void;
  onTriage: (kind: TriageKind) => void;
  onRetry: () => void;
}) {
  const parsed = parseLine(item.text);
  const replace = replacementAction(item.provenance);
  const titleId = `review-item-${String(index)}`;
  return (
    <li onFocus={onFocus}>
      <article
        aria-labelledby={titleId}
        className={`flex flex-col gap-3 rounded-lg border bg-surface p-4 shadow-sm transition-colors duration-(--duration-fast) ${
          active ? 'border-line-control' : 'border-line'
        }`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex h-6 items-center rounded-sm border px-2 text-xs tracking-wide uppercase ${BADGE[item.kind]}`}
          >
            {KIND_WORDS[item.kind].one}
          </span>
          {item.kind === 'drift' && DRIFTS.includes(item.reason) ? (
            <DriftChip drift={item.reason as DriftState} />
          ) : (
            // A drift reason names code:// addresses, which have no space to break at.
            <span className="min-w-0 text-sm wrap-anywhere text-fg-muted">{item.reason}</span>
          )}
          {pending ? (
            <PendingMark>
              {pending.label} ({pending.stalled ? 'still indexing' : 'indexing…'})
            </PendingMark>
          ) : null}
        </div>
        <p className="flex min-w-0 flex-wrap items-baseline gap-x-2">
          <Link
            ref={linkRef}
            id={titleId}
            to={inspectHref({ vault: item.vault, note: item.note, line: item.line_id })}
            className="text-lg text-fg underline-offset-2 hover:underline"
          >
            {noteName(item.note)}
          </Link>
          <span className="min-w-0 truncate text-sm text-fg-muted">
            {item.vault} · {item.note}
          </span>
        </p>
        <div className="flex min-w-0 flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {parsed.category ? <CategoryTag category={parsed.category} /> : null}
            <ProvenanceChip provenance={item.provenance} />
          </div>
          <p className="min-w-0">
            <LineText text={parsed.body || item.text} />
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {writable && !pending ? (
            <>
              <Button
                onClick={() => {
                  onTriage('endorse');
                }}
              >
                Endorse
              </Button>
              <Button
                onClick={() => {
                  onTriage('replace');
                }}
              >
                {replace}
              </Button>
              <Button
                onClick={() => {
                  onTriage('dismiss');
                }}
              >
                Dismiss
              </Button>
            </>
          ) : null}
          {pending?.stalled ? <Button onClick={onRetry}>Retry</Button> : null}
          <Link
            to={inspectHref({ vault: item.vault, note: item.note, line: item.line_id })}
            className="inline-flex h-9 items-center rounded-md px-3 text-md font-medium text-fg-muted hover:bg-surface-2 hover:text-fg"
            aria-label={`Open ${noteName(item.note)}, line ${item.line_id}, in the Inspector`}
          >
            Open
          </Link>
        </div>
      </article>
    </li>
  );
}

export default function ReviewPage() {
  const session = useReadySession();
  const api = useApi();
  const [params, setParams] = useSearchParams();
  const raw = params.get('kind');
  const kind = isReviewKind(raw) ? raw : undefined;
  const fetchPage = useMemo(() => reviewPages(api), [api]);
  const query = useMemo(() => (kind ? { kind } : {}), [kind]);
  const [selection, setTriage] = useState<{
    key: string;
    item: ReviewItem;
    kind: TriageKind;
  } | null>(null);
  const { state } = useSession();
  const recovery = state.status === 'ready' ? state.triage : undefined;
  useLayoutEffect(() => recovery?.close, [recovery]);
  const triage = recovery
    ? { item: recovery.draft.item, key: itemKey(recovery.draft.item), kind: recovery.draft.action }
    : selection;
  const closeTriage = () => {
    recovery?.close();
    setTriage(null);
  };
  const [hasDecisionCases, setHasDecisionCases] = useState(false);
  const queue = usePagedList(query, fetchPage, { keyOf: itemKey, pageSize: PAGE });
  const {
    counts,
    refresh: refreshCounts,
    refreshQuietly: refreshCountsQuietly,
  } = useReviewCounts(api);

  const [pending, setPending] = useState<Record<string, Pending>>({});
  const [announcement, setAnnouncement] = useState('');
  const links = useRef<Array<HTMLAnchorElement | null>>([]);

  const items = queue.items;
  // An item that joins or leaves above the row the person moved to does not move it to a
  // neighbour.
  const [active, setActive] = useKeptRow(items, itemKey);
  const waiting = items.some((i) => {
    const p = pending[itemKey(i)];
    return p !== undefined && !p.stalled;
  });

  // While a write waits for the index, read the queue and the written lines again once a
  // second (spec 8.4); a write the index shows loses its pending mark.
  const refreshQueue = useRef(queue.refresh);
  const pendingNow = useRef(pending);
  useEffect(() => {
    refreshQueue.current = queue.refresh;
    pendingNow.current = pending;
  });
  useEffect(() => {
    if (!waiting) return;
    const controller = new AbortController();
    const checking = new Set<string>();
    const timer = window.setInterval(() => {
      for (const [key, p] of Object.entries(pendingNow.current)) {
        if (p.stalled || checking.has(key)) continue;
        checking.add(key);
        void isIndexed(api, p.check, controller.signal).then((indexed) => {
          checking.delete(key);
          if (!indexed || controller.signal.aborted) return;
          setPending((prev) => {
            if (prev[key]?.check !== p.check) return prev;
            return Object.fromEntries(Object.entries(prev).filter(([k]) => k !== key));
          });
        });
      }
      const now = Date.now();
      setPending((prev) => {
        let changed = false;
        const next: Record<string, Pending> = {};
        for (const [key, p] of Object.entries(prev)) {
          const stall = !p.stalled && now - p.at >= INDEX_WAIT_MS;
          changed ||= stall;
          next[key] = stall ? { ...p, stalled: true } : p;
        }
        return changed ? next : prev;
      });
      refreshQueue.current();
      refreshCounts();
      window.dispatchEvent(new Event(REVIEW_CHANGED));
    }, INDEX_POLL_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [waiting, api, refreshCounts]);

  // A write made elsewhere while the inbox is open: an assistant's new inference joins
  // the queue, and a line it replaced leaves. The badge follows the same signal itself.
  // Not under an open composer: the queue stays as the person saw it when they chose
  // the item, and is read once when the composer closes.
  useMemoryRefresh(
    () => {
      queue.refreshQuietly();
      refreshCountsQuietly();
    },
    triage !== null,
    { onItsWay: queue.refreshingQuietly, callOff: queue.cancelQuiet },
  );

  const move = (step: number) => {
    if (items.length === 0) return;
    // From outside the list the first press lands on the remembered row; it does not skip it.
    const focused = document.activeElement;
    const at = links.current.findIndex((l) => l?.closest('li')?.contains(focused) ?? false);
    const from = at >= 0 ? at + step : Math.min(active, items.length - 1);
    const next = Math.min(Math.max(from, 0), items.length - 1);
    setActive(next);
    links.current[next]?.focus();
  };
  useCharacterKeys(
    triage
      ? {}
      : {
          j: () => {
            move(1);
          },
          k: () => {
            move(-1);
          },
        },
  );

  const retry = (key: string) => {
    setPending((prev) => {
      const p = prev[key];
      return p ? { ...prev, [key]: { ...p, at: Date.now(), stalled: false } } : prev;
    });
    queue.refresh();
  };

  return (
    <Page
      title="Review"
      description="Defects, drifted code:// anchors and unreviewed inferences, to endorse, correct, supersede or dismiss."
    >
      <KindFilter kind={kind} counts={counts} />
      {params.has('correction') || params.has('event') ? (
        <CorrectionImpact key={params.toString()} />
      ) : (
        <CaseList onHasCases={setHasDecisionCases} />
      )}
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>

      {queue.error ? (
        <div className="mb-4">
          <ErrorState error={queue.error} onRetry={queue.reload} />
        </div>
      ) : null}
      {queue.restarted ? (
        <p
          role="status"
          className="mb-4 rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg-muted"
        >
          The inbox changed while you paged through it, so it starts again from the first page.
        </p>
      ) : null}

      {queue.loading ? (
        <LoadingState label="Loading the inbox" lines={5} />
      ) : items.length === 0 ? (
        queue.error ? null : (
          <EmptyState
            icon={<InboxIcon size={22} />}
            title={
              params.has('correction') || params.has('event') || hasDecisionCases
                ? 'The inbox is empty.'
                : 'Nothing to review.'
            }
          >
            Defects and drifted anchors will land here.
          </EmptyState>
        )
      ) : (
        <>
          <ul aria-label="Review inbox" className="flex flex-col gap-3">
            {items.map((item, i) => {
              const key = itemKey(item);
              return (
                <ItemCard
                  key={key}
                  item={item}
                  index={i}
                  active={i === active}
                  writable={canWriteTo(session, item.vault)}
                  pending={pending[key]}
                  linkRef={(el) => {
                    links.current[i] = el;
                  }}
                  onFocus={() => {
                    setActive(i);
                  }}
                  onTriage={(kind) => {
                    setTriage({ key, item, kind });
                  }}
                  onRetry={() => {
                    retry(key);
                  }}
                />
              );
            })}
          </ul>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-fg-muted">
            <p className="tabular-nums">
              {queue.total !== undefined
                ? `Showing ${String(items.length)} of ${String(queue.total)}`
                : `Showing ${String(items.length)}`}
              {queue.cut ? '. Some lines were shortened to fit the answer.' : ''}
            </p>
            {queue.more ? (
              <Button onClick={queue.loadMore} aria-busy={queue.loadingMore || undefined}>
                {queue.loadingMore ? 'Loading more' : 'Load more'}
              </Button>
            ) : null}
          </div>
        </>
      )}

      {triage ? (
        <TriageDialog
          recovery={recovery}
          item={triage.item}
          kind={triage.kind}
          label={replacementAction(triage.item.provenance)}
          onCancel={closeTriage}
          onDone={(result, title) => {
            const { key, item, kind } = triage;
            closeTriage();
            const label =
              kind === 'replace' ? 'Superseded' : kind === 'dismiss' ? 'Dismissed' : 'Endorsed';
            setPending((prev) => ({
              ...prev,
              [key]: {
                label,
                at: Date.now(),
                stalled: false,
                check: {
                  written: result,
                  replacesRequired: kind === 'replace',
                },
              },
            }));
            if (kind === 'replace') {
              const next = new URLSearchParams(params);
              next.delete('event');
              next.set('vault', item.vault);
              next.set('note', item.note);
              next.set('line', item.line_id);
              next.set('correction', result.written[0]?.line_id ?? '');
              setParams(next);
              void api
                .call('read', {
                  vault: item.vault,
                  note: item.note,
                  verbosity: 'detailed',
                  max_lines: 2000,
                })
                .then(
                  (read) => read.lines?.find((line) => line.loc.line_id === item.line_id),
                  () => undefined,
                )
                .then((replaces) => {
                  // The read is done: check the original line when it was found, and
                  // otherwise only the written lines, so the item cannot wait forever.
                  setPending((prev) => {
                    const current = prev[key];
                    if (!current) return prev;
                    return {
                      ...prev,
                      [key]: {
                        ...current,
                        check: { ...current.check, replaces, replacesRequired: false },
                      },
                    };
                  });
                });
            }
            const n = result.written.length || 1;
            setAnnouncement(`Appended ${String(n)} ${n === 1 ? 'line' : 'lines'} to ${title}.`);
          }}
        />
      ) : null}
    </Page>
  );
}
