// The selected note's lines, beside the map: a listbox of its observation lines (the
// shared LineRow, words first; lineOrder.ts has their order), and for the line selected,
// what its author had read (evidence edges, labelled "Had read", spec 8.1 and 8.3); and
// the note's `[supersedes]` steps both ways. Selecting a line puts it in the address
// (`line=`), so Back restores it.

import { useId, useLayoutEffect, useMemo, useRef, type KeyboardEvent } from 'react';

import type { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';
import type { NoteLoc, ObsLine } from '../api/generated';
import {
  CodeGlyph,
  CategoryTag,
  LineRow,
  SupersededGlyph,
  SupersededMark,
  ProvenanceChip,
  replacedCount,
} from '../provenance';
import { useRepositoryNames } from './code/names';
import { decisionText } from './decisionText';
import { replacedLaterBy, type EvidenceItem, type Replacement } from './links';

export interface ShownLine {
  line: ObsLine;
  raw: string | undefined;
}

/** "1 second", "42 seconds". */
function seconds(n: number): string {
  return `${String(n)} second${n === 1 ? '' : 's'}`;
}

/**
 * A call that failed, with Try again. After a 429 or 503 that gives `Retry-After`, Try
 * again keeps its place and focus but does nothing until the wait is over (spec 9).
 */
function Failed({ what, error, onRetry }: { what: string; error: ApiError; onRetry: () => void }) {
  const { total, wait } = useRetryAfter(error);
  const why = useId();
  const waiting = wait > 0;
  return (
    <div className="text-sm text-fg-muted">
      <p role="alert">
        {what} could not be loaded: {error.message}{' '}
        <button
          type="button"
          aria-disabled={waiting || undefined}
          aria-describedby={waiting ? why : undefined}
          onClick={() => {
            if (!waiting) onRetry();
          }}
          className={waiting ? 'cursor-not-allowed text-fg-subtle' : 'text-accent underline'}
        >
          Try again
        </button>
        {waiting ? (
          <>
            {/* The count changes each second, so it is shown but not read out. */}
            <span aria-hidden="true" className="ms-1 tabular-nums">
              in {String(wait)} s
            </span>
            <span id={why} className="sr-only">
              {`The server asked to wait ${seconds(total ?? wait)} before trying again.`}
            </span>
          </>
        ) : null}
      </p>
      {/* Said once, when the wait is over. */}
      <p role="status" className="sr-only">
        {total !== undefined && total > 0 && !waiting ? 'You can try again now.' : ''}
      </p>
    </div>
  );
}

/** The note's lines; one may be selected. */
export function LineList({
  title,
  lines,
  truncated,
  startOf,
  loading,
  error,
  selected,
  day,
  markDay,
  onSelect,
  onRetry,
}: {
  title: string;
  lines: readonly ShownLine[];
  /** The read stopped before the note's end. */
  truncated: boolean;
  /** When a line of the note starts to hold: until then it has replaced nothing. */
  startOf: (loc: NoteLoc) => string | undefined;
  loading: boolean;
  error: ApiError | undefined;
  selected: string | null;
  /** The past day the lines are shown for (the UTC day of a time), or null for now. */
  day: string | null;
  /** The day the lines are marked for: `day`, or today for now. */
  markDay: string;
  onSelect: (lineId: string | null, how: 'push' | 'replace') => void;
  onRetry: () => void;
}) {
  const base = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const ids = lines.map((l) => l.line.loc.line_id);
  const at = selected === null ? -1 : ids.indexOf(selected);
  const optionId = (i: number) => `${base}-line-${String(i)}`;
  const lastOption = useRef<Element | null>(null);
  useLayoutEffect(() => {
    // Clearing a selection expands the list. Keep the old option visible in the
    // outer panel, but never scroll to a row removed by a date or note change.
    const list = listRef.current;
    const next = at >= 0 ? list?.children[at] : null;
    const target = next ?? lastOption.current;
    if (target && list?.contains(target)) target.scrollIntoView({ block: 'nearest' });
    lastOption.current = next ?? null;
  }, [at, selected]);
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = lines.length - 1;
    const next =
      event.key === 'ArrowDown'
        ? Math.min(last, at + 1)
        : event.key === 'ArrowUp'
          ? Math.max(0, at - 1)
          : event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? last
              : null;
    if (next === null || last < 0) return;
    event.preventDefault();
    const id = ids[next];
    if (id !== undefined && next !== at) {
      onSelect(id, 'replace');
    }
  };
  return (
    <section aria-labelledby={`${base}-head`}>
      <h3 id={`${base}-head`} className="mb-2 text-xs text-fg-subtle uppercase">
        Observation lines
      </h3>
      {error ? (
        <Failed what="The lines" error={error} onRetry={onRetry} />
      ) : loading && lines.length === 0 ? (
        <p role="status" className="text-sm text-fg-muted">
          Reading the note
        </p>
      ) : lines.length === 0 ? (
        <p className="text-sm text-fg-muted">
          {day !== null
            ? `No observation line of this note held on ${day}.`
            : 'This note has no observation lines.'}
          {truncated
            ? ' The note is longer than one read: only its first lines were looked at. The Inspector shows the rest.'
            : ''}
        </p>
      ) : (
        <>
          <div
            ref={listRef}
            role="listbox"
            tabIndex={0}
            aria-label={`Lines of ${title}`}
            aria-describedby={at < 0 ? `${base}-hint` : undefined}
            aria-activedescendant={at >= 0 ? optionId(at) : undefined}
            onKeyDown={onKeyDown}
            className={`flex flex-col gap-1 rounded-md focus-visible:outline-2 focus-visible:outline-focus ${selected ? 'max-h-28 overflow-y-auto' : ''}`}
          >
            {lines.map((l, i) => {
              const id = l.line.loc.line_id;
              const count = selected ? replacedCount(l.line, markDay, { raw: l.raw, startOf }) : 0;
              const isSelected = id !== undefined && id === selected;
              return (
                <div
                  key={id ?? i}
                  id={optionId(i)}
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => {
                    // The listbox takes focus, so the arrows go on from the line clicked.
                    listRef.current?.focus();
                    if (id !== undefined) onSelect(isSelected ? null : id, 'push');
                  }}
                  className={`cursor-pointer rounded-md border p-2 ${
                    isSelected
                      ? 'border-accent bg-accent-soft'
                      : 'border-transparent hover:bg-surface-2'
                  }`}
                >
                  {selected && l.raw !== undefined ? (
                    <>
                      <p className="line-clamp-2 text-sm wrap-anywhere text-fg">
                        {decisionText(l)}
                      </p>
                      <div className="mt-1 flex flex-wrap gap-1">
                        <CategoryTag category={l.line.category} />
                        <ProvenanceChip provenance={l.line.provenance} />
                        {count > 0 ? <SupersededMark count={count} /> : null}
                      </div>
                    </>
                  ) : (
                    <LineRow
                      line={l.line}
                      raw={l.raw}
                      asOf={markDay}
                      startOf={startOf}
                      wordsFirst
                    />
                  )}
                </div>
              );
            })}
          </div>
          {at < 0 ? (
            <p id={`${base}-hint`} className="mt-2 text-sm text-fg-muted">
              Select a line to see its evidence and what changed.
            </p>
          ) : null}
          {truncated ? (
            <p className="mt-2 text-sm text-fg-muted">
              The note is longer than one read: only its first lines are listed. The Inspector shows
              the rest.
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}

function shortCommit(commit: string): string {
  return commit.slice(0, 12);
}

/** What the selected line's author had read: readable notes, code and commits. */
export function HadRead({
  items,
  notes,
  more,
  loading,
  error,
  onSelectNote,
  onOpenNote,
  onRetry,
}: {
  items: readonly EvidenceItem[];
  notes: number;
  more: boolean;
  loading: boolean;
  error: ApiError | undefined;
  onSelectNote: (key: string) => void;
  onOpenNote: (vault: string, path: string) => void;
  onRetry: () => void;
}) {
  const head = useId();
  const names = useRepositoryNames(
    useMemo(() => items.flatMap((item) => (item.kind === 'note' ? [] : item.repo)), [items]),
  );
  return (
    <section aria-labelledby={head} aria-busy={loading || undefined}>
      <h3 id={head} className="mb-2 flex items-center gap-2 text-xs text-fg-subtle uppercase">
        <span
          aria-hidden="true"
          className="inline-block w-4 border-t border-dotted border-edge-evidence"
        />
        {/* Notes the viewer cannot read are never counted (spec 8.3). */}
        Had read {notes} {notes === 1 ? 'note' : 'notes'}
      </h3>
      {error ? (
        <Failed what="What the line's author had read" error={error} onRetry={onRetry} />
      ) : loading ? (
        <p role="status" className="text-sm text-fg-muted">
          Loading what the line&apos;s author had read
        </p>
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">
          No record of what this line&apos;s author had read that you can see.
        </p>
      ) : (
        <ul className="flex flex-col gap-1">
          {items.map((item) =>
            item.kind === 'note' ? (
              <li key={`n:${item.vault}/${item.note}`}>
                <button
                  type="button"
                  onClick={() => {
                    if (item.target) onSelectNote(item.target.key);
                    else onOpenNote(item.vault, item.note);
                  }}
                  className="flex min-h-7 w-full flex-col rounded-md px-2 py-1 text-left hover:bg-surface-2"
                >
                  <span className="truncate text-md text-fg">
                    {item.target?.note.title ?? item.note}
                  </span>
                  <span className="truncate font-mono text-mono text-fg-muted">
                    {item.vault} · {item.note}
                    {item.target ? '' : ' (opens in the Inspector)'}
                  </span>
                </button>
              </li>
            ) : (
              <li
                key={
                  item.kind === 'code'
                    ? `c:${item.repo}/${item.path}@${item.commit}:${String(item.lines ?? '')}`
                    : `k:${item.repo}@${item.commit}`
                }
                className="flex items-start gap-2 px-2 py-1 text-sm text-fg"
              >
                <CodeGlyph className="mt-1 shrink-0 text-edge-anchor" />
                <span title={item.repo} className="min-w-0 font-mono text-mono break-all">
                  {item.kind === 'code'
                    ? `${names.of(item.repo)} · ${item.path}${item.lines ? `:${String(item.lines[0])}-${String(item.lines[1])}` : ''} @ ${shortCommit(item.commit)}`
                    : `${names.of(item.repo)} @ ${shortCommit(item.commit)}`}
                </span>
              </li>
            ),
          )}
        </ul>
      )}
      {more ? (
        <p className="mt-1 text-sm text-fg-muted">
          More were read than are listed here; the Inspector lists them all.
        </p>
      ) : null}
    </section>
  );
}

/** The note's `[supersedes]` steps: what its lines replace, and what replaces them. */
export function Replacements({
  items,
  laterOf,
  more,
  error,
  onSelectNote,
  onOpenNote,
  onRetry,
}: {
  items: readonly Replacement[];
  /** For a replacement that has not started on the day shown: from when, if that is known. */
  laterOf: (item: Replacement) => { from: string | undefined } | undefined;
  more: boolean;
  error: ApiError | undefined;
  onSelectNote: (key: string) => void;
  onOpenNote: (vault: string, path: string) => void;
  onRetry: () => void;
}) {
  const head = useId();
  if (error) {
    return <Failed what="The note's replacements" error={error} onRetry={onRetry} />;
  }
  // A note with more relations than one answer holds may have replacements past it.
  if (items.length === 0 && !more) return null;
  return (
    <section aria-labelledby={head}>
      <h3 id={head} className="mb-2 text-xs text-fg-subtle uppercase">
        Replacements
      </h3>
      <ul className="flex flex-col gap-1">
        {items.map((r) => {
          const later = laterOf(r);
          return (
            <li key={`${r.direction}:${r.vault}/${r.note}#${r.lineId ?? ''}`}>
              <button
                type="button"
                onClick={() => {
                  if (r.target) onSelectNote(r.target.key);
                  else onOpenNote(r.vault, r.note);
                }}
                className="flex min-h-7 w-full items-start gap-2 rounded-md px-2 py-1 text-left hover:bg-surface-2"
              >
                <SupersededGlyph className="mt-1 shrink-0 text-edge-supersedes" />
                <span className="min-w-0 flex-1">
                  <span className="block text-sm text-fg-muted">
                    {r.direction === 'replaces'
                      ? 'Replaces'
                      : later
                        ? replacedLaterBy(later.from)
                        : 'Replaced by'}
                    {r.lineId ? (
                      <span className="ml-1 font-mono text-mono">#{r.lineId}</span>
                    ) : null}
                  </span>
                  <span className="block truncate text-md text-fg">
                    {r.target?.note.title ?? `${r.vault} · ${r.note}`}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      {more ? (
        <p className="mt-1 text-sm text-fg-muted">
          This note has more relations than one answer holds, so some replacements may not be
          listed; the Inspector shows every step.
        </p>
      ) : null}
    </section>
  );
}
