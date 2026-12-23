// The tree "Vaults you can read": the atlas's focus target (design spec 7, 11). Roving
// tabindex: one row is a tab stop; arrows, Home and End move; Right and Left open and
// close; Enter opens a note in the Inspector; Shift+arrows pan the map instead.
//
// The rows are one flat list: each states its level, position and set size, rather
// than holding its children in a nested group. A row's name then contains exactly what
// it shows (WCAG 2.5.3 Label in Name): nested, an open row's text would take in every
// row under it. A space separates a row's visible parts, so "org" and "3" read as two
// words.

import { useEffect, useMemo, useRef, type KeyboardEvent, type ReactNode } from 'react';

import { CitationGlyph, CodeGlyph, DriftGlyph } from '../provenance';
import type { TreeRow } from './tree';

export interface AtlasTreeProps {
  rows: readonly TreeRow[];
  /** The row that is the tab stop. */
  focusId: string | null;
  selectedKey: string | null;
  /** Ids of rows whose extra description (relations, glyphs) is rendered. */
  describe: (row: TreeRow) => string | null;
  onFocusRow: (row: TreeRow, fromKeyboard: boolean, clicked?: boolean) => void;
  onToggle: (row: TreeRow, open: boolean) => void;
  /** Loads a folder whose notes are not loaded (a row with `unloaded`). */
  onLoadFolder?: (row: TreeRow) => void;
  onOpen: (row: TreeRow) => void;
  onPan: (dx: number, dy: number) => void;
  /** Moving DOM focus to `focusId` is asked for by a counter, so re-renders do not steal focus. */
  focusRequest: number;
}

const PAN: Record<string, [number, number]> = {
  ArrowLeft: [1, 0],
  ArrowRight: [-1, 0],
  ArrowUp: [0, 1],
  ArrowDown: [0, -1],
};

function Glyphs({ row }: { row: TreeRow }) {
  const note = row.note;
  if (!note) return null;
  return (
    <span aria-hidden="true" className="flex shrink-0 items-center gap-1">
      {note.cites ? <CitationGlyph className="text-edge-citation" /> : null}
      {note.anchored ? <CodeGlyph className="text-edge-anchor" /> : null}
      {note.drifted > 0 ? <DriftGlyph drift="changed" className="text-drift-changed" /> : null}
    </span>
  );
}

const KIND_INK: Record<string, string> = {
  org: 'bg-vault-org',
  team: 'bg-vault-team',
  person: 'bg-vault-person',
  agent: 'bg-vault-agent',
};

function vaultInk(id: string): string {
  const head = id.split('/')[0] ?? '';
  return KIND_INK[head] ?? KIND_INK['org'] ?? '';
}

export function AtlasTree(props: AtlasTreeProps) {
  const { rows, focusId } = props;
  const refs = useRef(new Map<string, HTMLLIElement>());
  const index = useMemo(() => new Map(rows.map((r, i) => [r.id, i])), [rows]);
  const children = useMemo(() => {
    const map = new Map<string | null, TreeRow[]>();
    for (const row of rows) {
      const list = map.get(row.parent);
      if (list) list.push(row);
      else map.set(row.parent, [row]);
    }
    return map;
  }, [rows]);
  // The tab stop: the focused row if listed, else the selected note's, else the first.
  const tabStop = (focusId !== null && index.has(focusId) ? focusId : null) ?? rows[0]?.id ?? null;

  useEffect(() => {
    if (props.focusRequest === 0 || tabStop === null) return;
    const element = refs.current.get(tabStop);
    if (element && document.activeElement !== element) {
      element.focus();
      element.scrollIntoView({ block: 'nearest' });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when focus is asked for
  }, [props.focusRequest]);

  const move = (row: TreeRow | undefined) => {
    if (row) props.onFocusRow(row, true);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const current = tabStop === null ? undefined : rows[index.get(tabStop) ?? -1];
    if (!current) return;
    const pan = PAN[event.key];
    if (event.shiftKey && pan) {
      event.preventDefault();
      props.onPan(pan[0], pan[1]);
      return;
    }
    const at = index.get(current.id) ?? 0;
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        move(rows[at + 1]);
        break;
      case 'ArrowUp':
        event.preventDefault();
        move(rows[at - 1]);
        break;
      case 'Home':
        event.preventDefault();
        move(rows[0]);
        break;
      case 'End':
        event.preventDefault();
        move(rows[rows.length - 1]);
        break;
      case 'ArrowRight':
        event.preventDefault();
        if (current.expandable && !current.expanded) props.onToggle(current, true);
        else if (current.expanded) move(children.get(current.id)?.[0]);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        if (current.expanded) props.onToggle(current, false);
        else if (current.parent !== null) move(rows[index.get(current.parent) ?? -1]);
        break;
      case 'Enter':
        event.preventDefault();
        if (current.kind === 'note') props.onOpen(current);
        else if (current.unloaded) props.onLoadFolder?.(current);
        else if (current.expandable) props.onToggle(current, !current.expanded);
        break;
      case ' ':
        event.preventDefault();
        if (current.kind === 'note') props.onFocusRow(current, true);
        else if (current.unloaded) props.onLoadFolder?.(current);
        else if (current.expandable) props.onToggle(current, !current.expanded);
        break;
    }
  };

  const render = (row: TreeRow): ReactNode => {
    const selected = row.kind === 'note' && row.key === props.selectedKey;
    const description = props.describe(row);
    const descriptionId = description ? `atlas-desc-${index.get(row.id) ?? 0}` : undefined;
    return (
      <li
        key={row.id}
        ref={(el) => {
          if (el) refs.current.set(row.id, el);
          else refs.current.delete(row.id);
        }}
        role="treeitem"
        aria-level={row.level}
        aria-setsize={row.setsize}
        aria-posinset={row.posinset}
        aria-label={row.name}
        aria-describedby={descriptionId}
        aria-expanded={row.expandable ? row.expanded : undefined}
        aria-selected={row.kind === 'note' ? selected : undefined}
        aria-busy={row.busy || undefined}
        tabIndex={row.id === tabStop ? 0 : -1}
        data-row={row.id}
        onFocus={(event) => {
          if (event.target === event.currentTarget && row.id !== focusId)
            props.onFocusRow(row, false);
        }}
        className="outline-none [&:focus-visible>div]:outline-2 [&:focus-visible>div]:outline-offset-2 [&:focus-visible>div]:outline-focus [&:focus-visible>div]:outline-solid"
      >
        <div
          onClick={(event) => {
            event.currentTarget.parentElement?.focus();
            props.onFocusRow(row, false, true);
            if (row.unloaded) props.onLoadFolder?.(row);
            else if (row.expandable) props.onToggle(row, !row.expanded);
          }}
          onDoubleClick={() => {
            if (row.kind === 'note') props.onOpen(row);
          }}
          className={`mx-1 flex min-h-7 cursor-default items-center gap-2 rounded-md py-1 pr-2 text-md ${
            selected ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg hover:bg-surface-2'
          }`}
          style={{ paddingLeft: `${(row.level - 1) * 16 + 8}px` }}
        >
          <span
            aria-hidden="true"
            className="grid size-4 shrink-0 place-items-center text-fg-subtle"
          >
            {row.expandable ? (
              <svg
                width="10"
                height="10"
                viewBox="0 0 10 10"
                className={`transition-transform duration-(--duration-fast) ${row.expanded ? 'rotate-90' : ''}`}
              >
                <path
                  d="M3 1.5 7 5l-4 3.5"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            ) : row.kind === 'note' ? (
              <span
                className={`block size-2 rounded-full ${
                  row.count > 0 ? vaultInk(row.vault) : 'border border-line-control'
                }`}
              />
            ) : null}
          </span>
          {row.kind === 'vault' ? (
            <span
              aria-hidden="true"
              className={`size-2 shrink-0 rounded-sm ${vaultInk(row.vault)}`}
            />
          ) : null}
          <span
            className={`min-w-0 flex-1 truncate ${
              row.unloaded
                ? 'text-sm text-fg-subtle italic'
                : row.kind === 'folder'
                  ? 'text-sm text-fg-muted'
                  : row.kind === 'vault'
                    ? 'font-semibold'
                    : ''
            }`}
          >
            {row.text}
          </span>{' '}
          {row.unloaded || row.partOf !== undefined ? (
            <>
              <span aria-hidden="true" className="shrink-0 text-xs text-fg-subtle">
                {row.unloaded ? 'not loaded' : 'partial'}
              </span>{' '}
            </>
          ) : null}
          <Glyphs row={row} />
          <span className="shrink-0 text-xs text-fg-subtle tabular-nums">
            {row.busy ? 'loading…' : row.count.toLocaleString()}
          </span>
        </div>
        {description ? (
          <span id={descriptionId} className="sr-only">
            {description}
          </span>
        ) : null}
      </li>
    );
  };

  return (
    <ul
      role="tree"
      aria-label="Vaults you can read"
      onKeyDown={onKeyDown}
      data-atlas-keys=""
      className="py-1"
    >
      {rows.map(render)}
    </ul>
  );
}
