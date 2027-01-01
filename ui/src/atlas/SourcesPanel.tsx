// The sources of the notes on the map, and which notes cite each (design spec 8.1). It
// takes the place of the row of source marks that once ran along the bottom of an
// island: a source is on the map only at the end of a citation.

import { useEffect, useRef } from 'react';
import { Link } from 'react-router';

import { Button } from '../components/Button';
import { CitationGlyph } from '../provenance';
import type { SourceEntry } from './model';
import { inspectorHref } from './url';

function citedBy(notes: number): string {
  if (notes === 0) return 'no note shown cites it';
  return `cited by ${notes.toLocaleString()} ${notes === 1 ? 'note' : 'notes'}`;
}

export interface SourcesPanelProps {
  id: string;
  sources: readonly SourceEntry[];
  /** The key of the chosen source. */
  chosen: string | null;
  asOf: string | null;
  /** Said above the list when it may not be whole. */
  notice: string | null;
  onChoose: (source: SourceEntry | null) => void;
  onSelectNote: (key: string) => void;
}

export function SourcesPanel(props: SourcesPanelProps) {
  const { chosen, sources } = props;
  // Back from the Inspector: the chosen source is in a long list, so it is brought into view.
  // It may be known before the listing that has its row.
  const row = useRef<HTMLLIElement>(null);
  const listed = sources.some((source) => source.key === chosen);
  useEffect(() => {
    row.current?.scrollIntoView({ block: 'nearest' });
  }, [chosen, listed]);
  return (
    <section
      id={props.id}
      aria-label="Sources"
      className="absolute inset-y-0 left-0 z-10 flex w-80 flex-col overflow-y-auto border-line bg-surface shadow-md max-md:top-1/2 max-md:w-full max-md:border-t md:border-r"
    >
      {props.notice ? (
        <p className="m-3 mb-0 rounded-md bg-warning-soft p-2 text-sm text-fg">{props.notice}</p>
      ) : null}
      {sources.length === 0 ? (
        <p className="p-4 text-sm text-fg-muted">The notes loaded here have no sources.</p>
      ) : (
        <ul className="flex flex-col gap-1 p-2">
          {sources.map((source) => {
            const open = source.key === chosen;
            return (
              <li key={source.key} ref={open ? row : undefined}>
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => {
                    props.onChoose(open ? null : source);
                  }}
                  className={`flex w-full items-start gap-2 rounded-md px-2 py-2 text-left text-md ${
                    open ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg hover:bg-surface-2'
                  }`}
                >
                  <CitationGlyph className="mt-1 shrink-0 text-edge-citation" />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words">{source.title}</span>{' '}
                    <span className={`block text-sm ${open ? '' : 'text-fg-muted'}`}>
                      {citedBy(source.citations.length)}
                    </span>
                  </span>
                </button>
                {open ? (
                  <div className="flex flex-col gap-2 py-2 pr-2 pl-8">
                    {source.citations.length > 0 ? (
                      <ul aria-label={`Notes that cite ${source.title}`}>
                        {source.citations.map(({ from }) => (
                          <li key={from.key}>
                            <button
                              type="button"
                              onClick={() => {
                                props.onSelectNote(from.key);
                              }}
                              className="min-h-7 w-full rounded-md px-2 text-left text-md break-words text-fg hover:bg-surface-2"
                            >
                              {from.note.title}
                            </button>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    <Link
                      to={inspectorHref(source.vault, source.path, props.asOf)}
                      className="px-2 text-md font-medium text-accent underline underline-offset-2"
                    >
                      Open this source
                    </Link>
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** The bar above the map: where it is, the way back out of a folder, and its sources. */
export function MapBar({
  place,
  onAll,
  sources,
  open,
  controls,
  toggle,
  onToggle,
}: {
  /** What the map shows: a vault, a folder, or how many vaults. */
  place: string;
  /** Back to every group, while one is in view. */
  onAll: (() => void) | null;
  /** How many sources the notes loaded have; null while no vault is loaded. */
  sources: number | null;
  open: boolean;
  controls: string;
  toggle: React.Ref<HTMLButtonElement>;
  onToggle: () => void;
}) {
  return (
    <div className="flex min-h-11 flex-wrap items-center gap-2 border-b border-line bg-surface px-3 py-1">
      {onAll ? (
        <Button className="min-h-8" onClick={onAll}>
          <span aria-hidden="true">←</span> All groups
        </Button>
      ) : null}
      <p className="min-w-0 flex-1 truncate text-sm text-fg-muted" data-testid="atlas-place">
        {place}
      </p>
      <Button
        ref={toggle}
        className="min-h-8"
        aria-expanded={open}
        aria-controls={controls}
        disabled={sources === null}
        onClick={onToggle}
      >
        <CitationGlyph className="text-edge-citation" />
        {sources === null ? 'Sources' : `Sources (${sources.toLocaleString()})`}
      </Button>
    </div>
  );
}
