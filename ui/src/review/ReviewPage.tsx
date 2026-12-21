// The Review Inbox (design spec 8.5, wireframe 13.7): the triage queue of defects,
// drifted code:// anchors and unreviewed inferences in the vaults the caller reads.
// Each item shows the line, the reason, and Open; Endorse and the replacement action
// (Supersede on an #inferred or #hunch line, Correct otherwise) are offered only when
// the vault is writable. A write leaves the item in place, marked, until the index
// catches up (spec 8.4): the queue is read again once a second for up to 15 seconds.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { ReviewItem, ReviewKind } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { InboxIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState, ErrorState, LoadingState } from '../components/states';
import { usePagedList } from '../components/usePagedList';
import { Composer } from '../compose';
import { canWriteTo } from '../compose/access';
import { loadComposeRequest } from '../compose/request';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import type { ComposeRequest } from '../provenance';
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
import type { ApiError } from '../api/client';
import {
  KIND_WORDS,
  REVIEW_CHANGED,
  REVIEW_KINDS,
  isReviewKind,
  itemKey,
  reviewPages,
  useReviewCounts,
} from './data';
import { isIndexed, type IndexCheck } from './indexed';

/** How long a written item waits for the index before it offers Retry (spec 8.4). */
export const INDEX_WAIT_MS = 15_000;
/** How often the queue is read again meanwhile. */
export const INDEX_POLL_MS = 1_000;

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
  opening,
  openError,
  linkRef,
  onFocus,
  onCompose,
  onRetry,
}: {
  item: ReviewItem;
  index: number;
  active: boolean;
  writable: boolean;
  pending: Pending | undefined;
  opening: 'replace' | 'endorse' | undefined;
  openError: ApiError | undefined;
  linkRef: (el: HTMLAnchorElement | null) => void;
  onFocus: () => void;
  onCompose: (kind: 'replace' | 'endorse') => void;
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
            <span className="text-sm text-fg-muted">{item.reason}</span>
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
        {openError ? <ErrorState error={openError} /> : null}
        <div className="flex flex-wrap items-center gap-2">
          {writable && !pending ? (
            <>
              <Button
                aria-busy={opening === 'endorse' || undefined}
                onClick={() => {
                  onCompose('endorse');
                }}
              >
                {opening === 'endorse' ? 'Opening…' : 'Endorse'}
              </Button>
              <Button
                aria-busy={opening === 'replace' || undefined}
                onClick={() => {
                  onCompose('replace');
                }}
              >
                {opening === 'replace' ? 'Opening…' : replace}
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
  const [params] = useSearchParams();
  const raw = params.get('kind');
  const kind = isReviewKind(raw) ? raw : undefined;
  const fetchPage = useMemo(() => reviewPages(api), [api]);
  const query = useMemo(() => (kind ? { kind } : {}), [kind]);
  const queue = usePagedList(query, fetchPage, { keyOf: itemKey });
  const { counts, refresh: refreshCounts } = useReviewCounts(api);

  const [compose, setCompose] = useState<{ key: string; request: ComposeRequest } | null>(null);
  const [opening, setOpening] = useState<{ key: string; kind: 'replace' | 'endorse' } | null>(null);
  const [openError, setOpenError] = useState<{ key: string; error: ApiError } | null>(null);
  const [pending, setPending] = useState<Record<string, Pending>>({});
  const [announcement, setAnnouncement] = useState('');
  const [active, setActive] = useState(0);
  const links = useRef<Array<HTMLAnchorElement | null>>([]);

  const items = queue.items;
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
    compose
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

  const openComposer = useCallback(
    (item: ReviewItem, kind: 'replace' | 'endorse') => {
      const key = itemKey(item);
      if (opening) return;
      setOpening({ key, kind });
      setOpenError(null);
      loadComposeRequest(api, kind, item).then(
        (request) => {
          setOpening(null);
          setCompose({ key, request });
        },
        (error: unknown) => {
          setOpening(null);
          setOpenError({ key, error: error as ApiError });
        },
      );
    },
    [api, opening],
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
      description="Defects, drifted code:// anchors and unreviewed inferences, to endorse, correct or supersede."
    >
      <KindFilter kind={kind} counts={counts} />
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
          <EmptyState icon={<InboxIcon size={22} />} title="Nothing to review.">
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
                  opening={opening?.key === key ? opening.kind : undefined}
                  openError={openError?.key === key ? openError.error : undefined}
                  linkRef={(el) => {
                    links.current[i] = el;
                  }}
                  onFocus={() => {
                    setActive(i);
                  }}
                  onCompose={(k) => {
                    openComposer(item, k);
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

      {compose ? (
        <Composer
          request={compose.request}
          onCancel={() => {
            setCompose(null);
          }}
          onDone={(result) => {
            const { key, request } = compose;
            setCompose(null);
            setPending((prev) => ({
              ...prev,
              [key]: {
                label: request.kind === 'endorse' ? 'Endorsed' : 'Superseded',
                at: Date.now(),
                stalled: false,
                check: {
                  written: result,
                  replaces: request.kind === 'endorse' ? undefined : request.line,
                },
              },
            }));
            const n = result.written.length || 1;
            setAnnouncement(
              `Appended ${String(n)} ${n === 1 ? 'line' : 'lines'} to ${request.title}.`,
            );
          }}
        />
      ) : null}
    </Page>
  );
}
