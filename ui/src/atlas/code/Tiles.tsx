// The canvas of the code view: what a repository, a directory or a file holds, as tiles
// that fill the room there is (design spec 8.1). A long level is drawn a part at a time.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';

import { Button } from '../../components/Button';
import { CodeGlyph } from '../../provenance';
import { KindIcon } from './icons';
import { useRoving } from './useRoving';

export interface Tile {
  key: string;
  kind: 'dir' | 'file' | 'symbol';
  name: string;
  /** What it is and how much it holds, in words. */
  detail: string;
  /** A symbol's signature. */
  code?: string | undefined;
  /** Notes that point at it or below it. */
  notes: number;
}

/** How the server is asked for the rest of a level. */
export interface More {
  label: string;
  loading: boolean;
  load: () => void;
}

/** Tiles drawn at first, and by each press of Show more. */
export const TILES = 60;

export function Tiles({
  tiles,
  label,
  selected,
  notesCut,
  focusOn,
  onOpen,
  more,
  after,
}: {
  tiles: readonly Tile[];
  label: string;
  /** The key of the symbol whose details are shown. */
  selected: string | null;
  /** There are more links than were read, so a count of notes is a lower bound. */
  notesCut: boolean;
  /** The key of the tile to put the focus on, once it is drawn. */
  focusOn: string | null;
  onOpen: (key: string) => void;
  /** The level goes on past `tiles`: offered once all of them are drawn. */
  more?: More | null;
  /** What follows the tiles, once all of them are drawn. */
  after?: ReactNode;
}) {
  const box = useRef<HTMLUListElement>(null);
  const [limit, setLimit] = useState(TILES);
  // The tile to go back to is drawn, however far down its level it is.
  const wanted = focusOn === null ? -1 : tiles.findIndex((t) => t.key === focusOn);
  // So is the one whose details are shown.
  const chosen = selected === null ? -1 : tiles.findIndex((t) => t.key === selected);
  const least = Math.max(wanted, chosen);
  if (least >= limit) setLimit(Math.ceil((least + 1) / TILES) * TILES);
  const shown = tiles.slice(0, limit);
  const roving = useRoving(box, shown.length);
  // Once for each tile asked for: a later reading of the level moves no focus.
  const focused = useRef<string | null>(null);
  useEffect(() => {
    if (wanted < 0 || wanted >= limit) {
      if (focusOn === null) focused.current = null;
      return;
    }
    if (focused.current === focusOn) return;
    focused.current = focusOn;
    // Not from a control outside the code, such as the vault tree.
    const active = document.activeElement;
    if (active !== null && active !== document.body && !active.closest('[data-atlas-code]')) return;
    box.current?.querySelectorAll<HTMLElement>('[data-roving]')[wanted]?.focus();
  }, [focusOn, wanted, limit]);
  // The tiles there were when more was asked for: the focus goes on to the first new one,
  // unless the person has moved it meanwhile.
  const asked = useRef<ReadonlySet<string> | null>(null);
  const loading = more?.loading === true;
  useEffect(() => {
    const before = asked.current;
    if (before === null || loading) return;
    asked.current = null;
    const first = tiles.findIndex((t) => !before.has(t.key));
    const active = document.activeElement;
    if (first < 0 || (active !== document.body && !active?.closest('[data-more]'))) return;
    box.current?.querySelectorAll<HTMLElement>('[data-roving]')[first]?.focus();
  }, [tiles, loading]);
  return (
    <div className="flex min-h-full flex-col gap-3 p-4">
      <ul
        ref={box}
        role="list"
        aria-label={label}
        {...roving.list}
        className="grid flex-1 auto-rows-[minmax(88px,auto)] grid-cols-[repeat(auto-fill,minmax(200px,1fr))] content-start gap-3"
      >
        {shown.map((tile, i) => (
          <li key={tile.key} className="min-w-0">
            <button
              type="button"
              {...roving.item(i)}
              aria-current={tile.key === selected ? 'true' : undefined}
              title={tile.name}
              onClick={(event) => {
                // The second click of a double click would open what took this tile's place.
                if (event.detail > 1) return;
                onOpen(tile.key);
              }}
              className={`flex h-full w-full flex-col items-start gap-1 overflow-hidden rounded-lg border p-3 text-left shadow-sm transition-colors duration-(--duration-fast) ${
                tile.key === selected
                  ? 'border-accent bg-accent-soft text-accent-soft-fg'
                  : tile.kind === 'dir'
                    ? 'border-coast bg-land text-fg hover:border-accent'
                    : 'border-line bg-surface text-fg hover:border-accent'
              }`}
            >
              <span className="flex w-full min-w-0 items-center gap-2">
                <KindIcon kind={tile.kind} />
                <span className="truncate font-mono text-mono font-semibold">{tile.name}</span>
              </span>{' '}
              <span className="text-sm text-fg-muted">{tile.detail}</span>{' '}
              {tile.code ? (
                <span className="line-clamp-2 w-full font-mono text-mono break-all text-fg-muted">
                  {tile.code}
                </span>
              ) : null}{' '}
              {tile.notes > 0 ? (
                <span className="mt-auto inline-flex items-center gap-1 text-sm text-edge-anchor">
                  <CodeGlyph />
                  {tile.notes}
                  {notesCut ? ' or more' : ''} linked{' '}
                  {tile.notes === 1 && !notesCut ? 'note' : 'notes'}
                </span>
              ) : null}
            </button>
          </li>
        ))}
      </ul>
      {tiles.length > limit ? (
        <Button
          className="self-start"
          data-more=""
          onClick={() => {
            // The focus goes on to the first tile this adds.
            const next = limit;
            // Now, not in a later frame: that would take it from a field clicked meanwhile.
            flushSync(() => {
              setLimit(limit + TILES);
            });
            box.current?.querySelectorAll<HTMLElement>('[data-roving]')[next]?.focus();
          }}
        >
          Show {Math.min(TILES, tiles.length - limit)} more of {tiles.length}
        </Button>
      ) : more ? (
        <Button
          className="self-start"
          data-more=""
          aria-disabled={more.loading || undefined}
          onClick={() => {
            if (more.loading) return;
            asked.current = new Set(tiles.map((t) => t.key));
            // Room for the first of them.
            setLimit(Math.max(limit, Math.ceil((tiles.length + 1) / TILES) * TILES));
            more.load();
          }}
        >
          {more.loading ? 'Loading more…' : more.label}
        </Button>
      ) : (
        after
      )}
    </div>
  );
}
