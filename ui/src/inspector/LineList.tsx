// The note's lines, as a listbox (design spec 8.3, 11): every observation and relation in
// file order. Focus stays on the list; the selected line is its active descendant.
// Up and Down (and `j` and `k`, bound by the page) move between observation lines; Home
// and End jump. Relation rows are listed in place, and cannot be selected. Options hold
// no links.

import type { KeyboardEvent, RefObject } from 'react';

import type { NoteLoc } from '../api/generated';
import { CategoryTag, LineRow, LineText, PendingMark } from '../provenance';
import type { NoteRow } from '../provenance';
import { optionId, provisionalId, type ProvisionalRow } from './ids';

function RelationRow({ row }: { row: Extract<NoteRow, { kind: 'relation' }> }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-md">
      <span className="font-mono text-mono text-edge-relation">{row.type}</span>
      <span aria-hidden="true" className="text-fg-subtle">
        →
      </span>
      <span className="text-fg">{row.target}</span>
    </div>
  );
}

export function LineList({
  listRef,
  title,
  rows,
  selected,
  onSelect,
  provisional,
  activeProvisional,
  supersedingFor,
  onClear,
  clearable,
  onOpen,
  day,
  startOf,
}: {
  /** Escape: the selection is cleared (spec 6). */
  onClear: () => void;
  /** Something is selected or named in the address, so Escape has something to clear. */
  clearable: boolean;
  /** Below 1100px: Enter or a click opens the selected line's lineage drawer. */
  onOpen: ((number: number) => void) | undefined;
  listRef: RefObject<HTMLUListElement | null>;
  title: string;
  rows: readonly NoteRow[];
  /** The selected row's line number. */
  selected: number | undefined;
  onSelect: (number: number) => void;
  provisional: readonly ProvisionalRow[];
  /** A provisional row that holds the focus after an append. */
  activeProvisional: string | undefined;
  /** Line ids shown as "Superseded (indexing…)" until the index says so. */
  supersedingFor: ReadonlySet<string>;
  /** The day shown: a line replaced only later is not marked replaced. */
  day: string;
  /** When a line this note knows starts to hold (for `day`). */
  startOf: (loc: NoteLoc) => string | undefined;
}) {
  const selectable = rows.filter((r) => r.kind === 'observation').map((r) => r.number);

  const move = (to: number | undefined) => {
    if (to !== undefined) onSelect(to);
  };

  const keyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const at = selected === undefined ? -1 : selectable.indexOf(selected);
    let target: number | undefined;
    // With nothing selected, Down goes to the first line and Up to the last, as j and k.
    if (event.key === 'ArrowDown') target = selectable[Math.min(at + 1, selectable.length - 1)];
    else if (event.key === 'ArrowUp')
      target = selectable[at < 0 ? selectable.length - 1 : Math.max(at - 1, 0)];
    else if (event.key === 'Home') target = selectable[0];
    else if (event.key === 'End') target = selectable[selectable.length - 1];
    else if (event.key === 'Enter' && onOpen && selected !== undefined) {
      // A just-written line holds the focus and has no lineage yet: nothing to open.
      if (activeProvisional !== undefined) return;
      event.preventDefault();
      onOpen(selected);
      return;
    } else if (event.key === 'Escape' && clearable) {
      event.preventDefault();
      onClear();
      return;
    } else return;
    event.preventDefault();
    move(target);
  };

  const active =
    activeProvisional !== undefined
      ? provisionalId(activeProvisional)
      : selected !== undefined
        ? optionId(selected)
        : undefined;

  return (
    <ul
      ref={listRef}
      role="listbox"
      aria-label={`Lines of ${title}`}
      tabIndex={0}
      aria-activedescendant={active}
      onKeyDown={keyDown}
      className="flex flex-col gap-1 rounded-lg p-1"
    >
      {rows.map((row) =>
        row.kind === 'observation' ? (
          <li
            key={row.number}
            id={optionId(row.number)}
            role="option"
            aria-selected={row.number === selected && activeProvisional === undefined}
            data-line-id={row.line.loc.line_id}
            onClick={() => {
              onSelect(row.number);
              // The list keeps the focus, so its keys work after a click.
              listRef.current?.focus({ preventScroll: true });
              onOpen?.(row.number);
            }}
            className={`relative cursor-pointer scroll-mt-4 rounded-md border px-4 py-3 transition-colors duration-(--duration-fast) ${
              row.number === selected && activeProvisional === undefined
                ? 'border-accent bg-accent-soft before:absolute before:inset-y-2 before:left-0 before:w-1 before:rounded-full before:bg-accent'
                : 'border-transparent hover:bg-surface-2'
            }`}
          >
            <LineRow
              line={row.line}
              raw={row.raw}
              asOf={day}
              startOf={startOf}
              marks={
                row.line.loc.line_id && supersedingFor.has(row.line.loc.line_id) ? (
                  <PendingMark>Superseded (indexing…)</PendingMark>
                ) : undefined
              }
            />
          </li>
        ) : (
          <li
            key={row.number}
            id={optionId(row.number)}
            role="option"
            aria-selected={false}
            aria-disabled="true"
            aria-label={`Relation ${row.type} ${row.target}`}
            className="rounded-md px-4 py-2"
          >
            <RelationRow row={row} />
          </li>
        ),
      )}
      {provisional.map((p) => (
        <li
          key={p.line_id}
          id={provisionalId(p.line_id)}
          role="option"
          aria-selected={activeProvisional === p.line_id}
          className={`rounded-md border border-dashed px-4 py-3 ${
            activeProvisional === p.line_id ? 'border-accent bg-accent-soft' : 'border-line-control'
          }`}
        >
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <PendingMark>Appended (indexing…)</PendingMark>
              {p.text ? <ProvisionalCategory text={p.text} /> : null}
            </div>
            {p.text ? (
              <p className="min-w-0">
                <LineText text={p.text.replace(/^\s*- /, '')} />
              </p>
            ) : (
              <p className="font-mono text-mono text-fg-muted">#{p.line_id}</p>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function ProvisionalCategory({ text }: { text: string }) {
  const match = /^\s*- \[([^\]]+)\]/.exec(text);
  return match?.[1] ? <CategoryTag category={match[1]} /> : null;
}
