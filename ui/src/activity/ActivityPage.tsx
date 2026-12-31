// Agent Activity (design spec 8.5, wireframe 13.6): what agents wrote into the vaults
// the caller reads, newest first. Each row is one write: its time, the agent and the
// person it acted for, the note, and every line it wrote with its category and
// provenance. A line opens the inspector on that line; "What it had read" opens its
// evidence. Filters: agent, vault, provenance, date; all in the URL.

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { Provenance } from '../api/generated';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { ActivityIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState, ErrorState, LoadingState } from '../components/states';
import { useKeptRow } from '../components/useKeptRow';
import { usePagedList } from '../components/usePagedList';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import {
  AuthorChip,
  CategoryTag,
  LineText,
  PROVENANCES,
  ProvenanceChip,
  inspectHref,
  parseLine,
} from '../provenance';
import {
  PAGE,
  filtersFrom,
  useActivitySource,
  type ActivityFilters,
  type ActivityWrite,
} from './data';
import { Impact } from './impact/Impact';
import { ActivitySnapshot } from './value/ActivitySnapshot';

const INPUT =
  'min-h-9 w-full min-w-0 rounded-md border border-line-control bg-surface-2 px-3 py-1 text-md text-fg placeholder:text-fg-subtle';
const LABEL = 'text-sm font-medium text-fg-muted';

function asProvenance(value: string | null): Provenance {
  return value === 'stated' || value === 'inferred' || value === 'hunch' ? value : null;
}

/** `14:02`, in the reader's time zone. */
function clock(t: Date): string {
  return t.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

/** "Today", "Yesterday", or the date. */
function dayLabel(t: Date, now: Date): string {
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(now) - start(t)) / 86_400_000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  return t.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    ...(t.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  });
}

function dayKey(t: Date): string {
  return `${String(t.getFullYear())}-${String(t.getMonth())}-${String(t.getDate())}`;
}

/** The day label each row shows: its day, on the first row of that day; else null. */
function dayHeadings(writes: readonly ActivityWrite[], now: Date): Array<string | null> {
  let last = '';
  return writes.map((write) => {
    const t = new Date(write.t);
    if (Number.isNaN(t.getTime())) return null;
    const key = dayKey(t);
    if (key === last) return null;
    last = key;
    return dayLabel(t, now);
  });
}

function noteName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}

type FilterName = 'agent' | 'vault' | 'prov' | 'since' | 'until' | 'clear';

function Filters({
  filters,
  vaults,
  onChange,
}: {
  filters: ActivityFilters;
  vaults: readonly string[];
  onChange: (name: FilterName, value: string) => void;
}) {
  // The agent field updates the URL once typing pauses, and follows the URL when it
  // changes otherwise (Clear filters, Back).
  const inUrl = filters.agent ?? '';
  const [agent, setAgent] = useState(inUrl);
  const [seen, setSeen] = useState(inUrl);
  if (inUrl !== seen) {
    setSeen(inUrl);
    if (agent.trim() !== inUrl) setAgent(inUrl);
  }
  const change = useRef(onChange);
  useEffect(() => {
    change.current = onChange;
  });
  useEffect(() => {
    if (agent.trim() === inUrl) return;
    const timer = window.setTimeout(() => {
      change.current('agent', agent.trim());
    }, 300);
    return () => {
      window.clearTimeout(timer);
    };
  }, [agent, inUrl]);

  const active = Object.keys(filters).length > 0;
  return (
    <section
      aria-label="Activity filters"
      className="mb-6 grid grid-cols-1 gap-3 rounded-lg border border-line bg-surface p-4 shadow-sm sm:grid-cols-2 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto] lg:items-end"
    >
      <div className="flex flex-col gap-1">
        <label htmlFor="activity-agent" className={LABEL}>
          Agent
        </label>
        <input
          id="activity-agent"
          type="search"
          className={INPUT}
          value={agent}
          placeholder="claude-code"
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => {
            setAgent(e.target.value);
          }}
        />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="activity-vault" className={LABEL}>
          Vault
        </label>
        <select
          id="activity-vault"
          className={INPUT}
          value={filters.vault ?? ''}
          onChange={(e) => {
            onChange('vault', e.target.value);
          }}
        >
          <option value="">All vaults</option>
          {vaults.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="activity-prov" className={LABEL}>
          Provenance
        </label>
        <select
          id="activity-prov"
          className={INPUT}
          value={filters.provenance ?? ''}
          onChange={(e) => {
            onChange('prov', e.target.value);
          }}
        >
          <option value="">Any</option>
          {PROVENANCES.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="activity-since" className={LABEL}>
          Since
        </label>
        <input
          id="activity-since"
          type="date"
          className={`${INPUT} tabular-nums`}
          value={filters.since ?? ''}
          max={filters.until}
          onChange={(e) => {
            onChange('since', e.target.value);
          }}
        />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="activity-until" className={LABEL}>
          Until
        </label>
        <input
          id="activity-until"
          type="date"
          className={`${INPUT} tabular-nums`}
          value={filters.until ?? ''}
          min={filters.since}
          onChange={(e) => {
            onChange('until', e.target.value);
          }}
        />
      </div>
      <div>
        <Button
          variant="ghost"
          disabled={!active}
          onClick={() => {
            onChange('clear', '');
          }}
        >
          Clear filters
        </Button>
      </div>
    </section>
  );
}

function WriteRow({
  write,
  dayHeading,
  linkRef,
  onFocus,
}: {
  write: ActivityWrite;
  dayHeading: ReactNode;
  linkRef: (el: HTMLAnchorElement | null) => void;
  onFocus: () => void;
}) {
  const t = new Date(write.t);
  const valid = !Number.isNaN(t.getTime());
  const first = write.lines[0];
  return (
    <li onFocus={onFocus} className="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-4">
      <div className="pt-4 text-end text-sm text-fg-muted tabular-nums">
        {dayHeading}
        <time dateTime={write.t} title={valid ? t.toLocaleString() : write.t}>
          {valid ? clock(t) : write.t}
        </time>
      </div>
      <article
        aria-label={`${write.author.actor} wrote to ${write.note}`}
        className="flex min-w-0 flex-col gap-3 border-b border-line py-4"
      >
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          <AuthorChip author={write.author} />
          {write.author.model ? (
            <span className="font-mono text-mono text-fg-muted">{write.author.model}</span>
          ) : null}
          <span className="min-w-0 truncate text-sm text-fg-muted">
            <span className="text-fg">{write.vault}</span>
            {' · '}
            <Link
              // A write with no line the caller reads still has a place for j and k.
              ref={first ? undefined : linkRef}
              to={inspectHref({ vault: write.vault, note: write.note })}
              className="underline-offset-2 hover:text-fg hover:underline"
            >
              {noteName(write.note)}
            </Link>
          </span>
        </div>
        <ul className="flex flex-col gap-2" aria-label={`Lines of write ${write.write_id}`}>
          {write.lines.map((line, i) => {
            const body = parseLine(line.text).body || line.text;
            return (
              <li key={line.line_id} className="flex min-w-0 flex-col gap-1">
                <div className="flex flex-wrap items-center gap-2">
                  <CategoryTag category={line.category} />
                  <ProvenanceChip provenance={asProvenance(line.provenance)} />
                </div>
                <Link
                  ref={i === 0 ? linkRef : undefined}
                  to={inspectHref({ vault: write.vault, note: write.note, line: line.line_id })}
                  className="-mx-2 rounded-md px-2 py-1 hover:bg-surface-2"
                >
                  <span className="sr-only">Open line {line.line_id}: </span>
                  <LineText text={body} />
                </Link>
              </li>
            );
          })}
          {write.lines.length === 0 ? (
            <li className="text-sm text-fg-muted">No line of this write is in a vault you read.</li>
          ) : null}
        </ul>
        {first ? (
          <p>
            <Link
              to={`${inspectHref({ vault: write.vault, note: write.note, line: first.line_id })}#evidence`}
              className="text-sm font-medium text-accent underline-offset-2 hover:underline"
            >
              What it had read
              <span className="sr-only"> before writing line {first.line_id}</span>
            </Link>
          </p>
        ) : null}
      </article>
    </li>
  );
}

const writeKey = (write: ActivityWrite) => write.write_id;

export default function ActivityPage() {
  const [params] = useSearchParams();
  const reuse = params.get('view') === 'reuse';
  const next = new URLSearchParams(params);
  if (reuse) next.delete('view');
  else next.set('view', 'reuse');
  return (
    <Page
      title="Activity"
      description={
        reuse
          ? 'What one agent received from another, and where it used it. Covers all readable vaults, independent of write log filters.'
          : 'What agents wrote into the vaults you read, newest first, over stdio and HTTP alike.'
      }
      actions={
        <Link
          className="rounded-md border border-line-control px-3 py-2 text-md text-accent hover:underline"
          to={{ search: next.toString() }}
        >
          {reuse ? 'Write log' : 'Knowledge reuse'}
        </Link>
      }
    >
      {reuse ? <Impact /> : <WriteLog />}
    </Page>
  );
}

function WriteLog() {
  const session = useReadySession();
  const [params, setParams] = useSearchParams();
  const vaults = session.vaults.read;
  const filters = useMemo(() => filtersFrom(params, vaults), [params, vaults]);
  const source = useActivitySource();
  const list = usePagedList(filters, source, { keyOf: writeKey, pageSize: PAGE });
  // A write made while the page is open joins the list (spec 8.5): the rows shown are
  // read again and stay meanwhile, so the list neither empties nor loses its place.
  useMemoryRefresh(list.refreshQuietly);
  const links = useRef<Array<HTMLAnchorElement | null>>([]);
  const [now] = useState(() => new Date());

  const setFilter = (name: FilterName, value: string) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (name === 'clear') {
          for (const k of ['agent', 'vault', 'prov', 'since', 'until']) next.delete(k);
        } else {
          if (value) next.set(name, value);
          else next.delete(name);
        }
        return next;
      },
      // Each filter is a step Back undoes; typing on in the agent box refines one step.
      { replace: name === 'agent' && value !== '' && params.has('agent') },
    );
  };

  const writes = list.items;
  // A write that joins above the row the person moved to does not move it to a neighbour.
  const [active, setActive] = useKeptRow(writes, writeKey);
  const move = (step: number) => {
    if (writes.length === 0) return;
    // From outside the list the first press lands on the remembered row; it does not skip it.
    const focused = document.activeElement;
    const at = links.current.findIndex((l) => l?.closest('li')?.contains(focused) ?? false);
    const from = at >= 0 ? at + step : Math.min(active, writes.length - 1);
    const next = Math.min(Math.max(from, 0), writes.length - 1);
    setActive(next);
    links.current[next]?.focus();
  };
  useCharacterKeys({
    j: () => {
      move(1);
    },
    k: () => {
      move(-1);
    },
  });

  const filtered = Object.keys(filters).length > 0;
  const headings = dayHeadings(writes, now);
  return (
    <>
      <Filters filters={filters} vaults={vaults} onChange={setFilter} />
      {!list.loading && (
        <ActivitySnapshot key={JSON.stringify([session, filters])} filters={filters} log={list} />
      )}

      {list.error ? (
        <div className="mb-4">
          <ErrorState error={list.error} onRetry={list.reload} />
        </div>
      ) : null}
      {list.restarted ? (
        <p
          role="status"
          className="mb-4 rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg-muted"
        >
          New writes arrived while you paged, so the list starts again from the newest.
        </p>
      ) : null}

      {list.loading ? (
        <LoadingState label="Loading activity" lines={5} />
      ) : writes.length === 0 ? (
        list.error ? null : filtered ? (
          <EmptyState
            icon={<ActivityIcon size={22} />}
            title="No agent writes match these filters."
            action={
              <Button
                onClick={() => {
                  setFilter('clear', '');
                }}
              >
                Clear filters
              </Button>
            }
          />
        ) : (
          <EmptyState icon={<ActivityIcon size={22} />} title="No agent writes yet.">
            When an agent appends to a vault you read, the write is listed here with what it wrote.
          </EmptyState>
        )
      ) : (
        <>
          <ol aria-label="Agent writes" className="flex flex-col">
            {writes.map((write, i) => {
              const label = headings[i];
              const heading = label ? (
                <span className="mb-1 block font-medium text-fg">{label}</span>
              ) : null;
              return (
                <WriteRow
                  key={write.write_id}
                  write={write}
                  dayHeading={heading}
                  linkRef={(el) => {
                    links.current[i] = el;
                  }}
                  onFocus={() => {
                    setActive(i);
                  }}
                />
              );
            })}
          </ol>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-fg-muted">
            <p className="tabular-nums">
              {`${String(writes.length)} ${writes.length === 1 ? 'write' : 'writes'}`}
              {list.cut ? '. Some lines were shortened to fit the answer.' : ''}
            </p>
            {list.more ? (
              <Button onClick={list.loadMore} aria-busy={list.loadingMore || undefined}>
                {list.loadingMore ? 'Loading more' : 'Load more'}
              </Button>
            ) : null}
          </div>
        </>
      )}
    </>
  );
}
