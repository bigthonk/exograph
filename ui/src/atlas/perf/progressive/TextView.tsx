// The prototype's text view (issue 423): the rows of text-rows.ts in one scrolling list.
// Only the rows in view are in the document, so the list costs the same at 2,000 rows as
// at 20; each row says its position and the size of the whole list for assistive
// technology. While pages arrive above what is being read, the row at the top of the
// view is held where it is, so the text does not jump.

import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';

import type { TextRow } from './text-rows';

/** Every row is this tall, in CSS pixels. */
export const ROW_HEIGHT = 28;
/** Rows kept in the document above and below the view. */
const OVERSCAN = 12;

const INDENT: Record<TextRow['level'], string> = { 1: 'pl-3', 2: 'pl-6', 3: 'pl-10' };

export interface TextViewProps {
  rows: readonly TextRow[];
  /** The key of the selected note. */
  selectedKey: string | null;
  focusedVault: string | null;
  onPickVault: (vault: string) => void;
  onPickNote: (key: string) => void;
}

export function TextView({
  rows,
  selectedKey,
  focusedVault,
  onPickVault,
  onPickNote,
}: TextViewProps) {
  const box = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ top: 0, height: 0 });
  // The row at the top of the view, and how far it is scrolled past: what stays put.
  const anchor = useRef<{ id: string; offset: number } | null>(null);
  const index = useMemo(() => new Map(rows.map((row, i) => [row.id, i])), [rows]);

  const measure = useCallback(() => {
    const el = box.current;
    if (!el) return;
    const top = el.scrollTop;
    const first = rows[Math.floor(top / ROW_HEIGHT)];
    anchor.current = first ? { id: first.id, offset: top % ROW_HEIGHT } : null;
    setView((was) =>
      was.top === top && was.height === el.clientHeight ? was : { top, height: el.clientHeight },
    );
  }, [rows]);

  // Rows came or went above the view: scroll so the anchored row is where it was.
  useLayoutEffect(() => {
    const el = box.current;
    const held = anchor.current;
    if (el && held) {
      const at = index.get(held.id);
      if (at !== undefined) {
        const top = at * ROW_HEIGHT + held.offset;
        if (Math.abs(el.scrollTop - top) >= 1) el.scrollTop = top;
      }
    }
    measure();
  }, [index, measure]);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, [measure]);

  const first = Math.max(0, Math.floor(view.top / ROW_HEIGHT) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((view.top + view.height) / ROW_HEIGHT) + OVERSCAN);

  return (
    <div
      ref={box}
      onScroll={measure}
      // A scrolling region is reached and scrolled with the keyboard.
      tabIndex={0}
      role="region"
      aria-label="Vaults, folders and notes as text"
      data-testid="progressive-text"
      className="min-h-0 flex-1 overflow-y-auto focus-visible:outline-2 focus-visible:outline-accent"
    >
      <ul className="relative" style={{ height: rows.length * ROW_HEIGHT }}>
        {rows.slice(first, last).map((row, i) => {
          const at = first + i;
          const current = row.kind === 'note' ? row.key === selectedKey : false;
          const label = (
            <>
              <span
                className={`min-w-0 flex-1 truncate ${row.kind === 'note' ? '' : 'font-medium'}`}
              >
                {row.text}
              </span>
              <span className="shrink-0 text-xs text-fg-muted tabular-nums">{row.detail}</span>
            </>
          );
          const inner = `flex h-full w-full items-center gap-2 pr-3 text-left text-sm text-fg ${INDENT[row.level]}`;
          return (
            <li
              key={row.id}
              aria-setsize={rows.length}
              aria-posinset={at + 1}
              data-row={row.kind}
              className="absolute inset-x-0"
              style={{ top: at * ROW_HEIGHT, height: ROW_HEIGHT }}
            >
              {row.kind === 'folder' ? (
                <div className={inner}>{label}</div>
              ) : (
                <button
                  type="button"
                  aria-current={
                    current || (row.kind === 'vault' && row.vault === focusedVault)
                      ? 'true'
                      : undefined
                  }
                  onClick={() => {
                    if (row.kind === 'vault') onPickVault(row.vault);
                    else if (row.key) onPickNote(row.key);
                  }}
                  className={`${inner} hover:bg-surface-2 aria-[current=true]:bg-accent-soft`}
                >
                  {label}
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
