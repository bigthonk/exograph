// The selected note, beside the map (design spec 13.2): what it says, then what it holds,
// who wrote it, what it relates to, and the ways on: the Inspector, neighbourhood focus,
// and a new observation, which is off while the map shows a past date.

import { useLayoutEffect, useRef, type ReactNode } from 'react';

import { Button } from '../components/Button';
import {
  AuthorGlyph,
  CategoryTag,
  CitationGlyph,
  CodeGlyph,
  DriftGlyph,
  ProvenanceGlyph,
  SupersededGlyph,
  driftLabel,
} from '../provenance';
import { Kbd } from '../components/Kbd';
import { CloseIcon, FocusIcon, OpenIcon } from './icons';
import type { PlacedNote } from './layout';
import type { LineMark } from './render';
import { shownLines } from './tree';

export interface NotePanelProps {
  note: PlacedNote;
  lineFocused: boolean;
  asOf: string | null;
  canWrite: boolean;
  relations: ReadonlyArray<{ text: string; target: PlacedNote }>;
  lineMarks: readonly LineMark[] | null;
  /** Drift of the note's anchors, from its lines, when read. */
  drift: ReadonlyArray<'changed' | 'gone' | 'unresolved'>;
  /**
   * Lines replaced by the day shown, once all of them were read. Until then the map's own
   * count stands, which has the replacements still to come as well.
   */
  superseded?: number | undefined;
  neighbourhood: boolean;
  onOpen: () => void;
  onNeighbourhood: () => void;
  onNewObservation: () => void;
  onSelect: (key: string) => void;
  onClose: () => void;
  /** The note's lines and links (NoteLines.tsx), before anything that counts them. */
  children?: ReactNode;
}

const DRIFT_INK = {
  changed: 'text-drift-changed',
  gone: 'text-drift-gone',
  unresolved: 'text-drift-unresolved',
} as const;

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <dt className="text-xs text-fg-subtle uppercase">{label}</dt>
      <dd className="text-md text-fg">{children}</dd>
    </div>
  );
}

/** A count beside the shared mark for what it counts (the provenance glyphs). */
function Count({ n, word, glyph }: { n: number; word: string; glyph: ReactNode }) {
  if (n === 0) return null;
  return (
    <span className="inline-flex items-center gap-1 tabular-nums">
      {glyph}
      {n} {word}
    </span>
  );
}

function Mark({ glyph, children }: { glyph: ReactNode; children: ReactNode }) {
  return (
    <li className="flex items-center gap-2">
      <span className="grid w-5 place-items-center">{glyph}</span>
      {children}
    </li>
  );
}

export function NotePanel(props: NotePanelProps) {
  const { note: placed, asOf } = props;
  const note = placed.note;
  const lines = shownLines(note, asOf);
  const superseded = props.superseded ?? note.superseded;
  const writesOff = asOf !== null;
  const reason = writesOff
    ? 'Writes are off while the map shows a past date. Return to Now to write.'
    : !props.canWrite
      ? 'You can read this vault and cannot write to it.'
      : null;
  // The panel or its details scroll, by its height. Another note starts at its top.
  const panel = useRef<HTMLElement>(null);
  const details = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    for (const box of [panel.current, details.current]) if (box) box.scrollTop = 0;
  }, [placed.key]);
  return (
    <aside
      ref={panel}
      aria-labelledby="atlas-note-title"
      className="flex h-full w-80 max-w-full shrink-0 flex-col overflow-y-auto [container-type:size] border-l border-line bg-surface shadow-md max-[1100px]:absolute max-[1100px]:inset-y-0 max-[1100px]:right-0 max-[1100px]:z-20"
    >
      <header className="flex items-start gap-2 border-b border-line p-4">
        <div className="min-w-0 flex-1">
          <h2 id="atlas-note-title" className="text-lg break-words text-fg">
            {note.title}
          </h2>
          <p
            className="mt-1 truncate font-mono text-mono text-fg-muted"
            title={`${note.vault}/${note.path}`}
          >
            {note.vault} · {note.path}
          </p>
        </div>
        <button
          type="button"
          onClick={props.onClose}
          title="Clear the selection (Escape)"
          className="grid size-8 shrink-0 place-items-center rounded-md text-fg-muted hover:bg-surface-2 hover:text-fg"
        >
          <CloseIcon size={16} />
          <span className="sr-only">Clear the selection</span>
        </button>
      </header>
      {/* The details scroll between the title and the buttons. A phone leaves too little height
          for that: there the panel scrolls as one, and stays off the date controls below it. */}
      <div
        ref={details}
        className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4 [@container(max-height:24rem)]:flex-none [@container(max-height:24rem)]:overflow-visible"
      >
        {props.children}
        <dl className={props.lineFocused ? 'hidden' : 'flex flex-col gap-4'}>
          <Row label={asOf === null ? 'Lines' : `Lines valid on ${asOf}`}>
            <span className="tabular-nums">
              {lines}
              {asOf !== null && note.lines !== lines ? (
                <span className="text-fg-muted"> of {note.lines}</span>
              ) : null}
            </span>
            {lines === 0 ? <span className="ml-2 text-fg-muted">(no lines shown)</span> : null}
          </Row>
          {lines > 0 ? (
            <Row label="Provenance">
              <span className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
                <Count
                  n={note.prov.stated}
                  word="stated"
                  glyph={<ProvenanceGlyph provenance="stated" className="text-prov-stated" />}
                />
                <Count
                  n={note.prov.inferred}
                  word="inferred"
                  glyph={<ProvenanceGlyph provenance="inferred" className="text-prov-inferred" />}
                />
                <Count
                  n={note.prov.hunch}
                  word="hunch"
                  glyph={<ProvenanceGlyph provenance="hunch" className="text-prov-hunch" />}
                />
                <Count
                  n={note.prov.none}
                  word="no provenance tag"
                  glyph={<ProvenanceGlyph provenance={null} className="text-fg-muted" />}
                />
              </span>
            </Row>
          ) : null}
          {note.kinds.human + note.kinds.ai > 0 ? (
            <Row label="Authors">
              <span className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
                <Count
                  n={note.kinds.human}
                  word="human"
                  glyph={<AuthorGlyph shape="human" className="text-author-human" />}
                />
                <Count
                  n={note.kinds.ai}
                  word="AI"
                  glyph={<AuthorGlyph shape="ai" className="text-author-ai" />}
                />
              </span>
            </Row>
          ) : null}
          {note.categories.length > 0 ? (
            <Row label="Categories">
              <span className="flex flex-wrap gap-1">
                {note.categories.map((c) => (
                  <CategoryTag key={c} category={c} />
                ))}
              </span>
            </Row>
          ) : null}
          {note.cites ||
          note.anchored ||
          superseded > 0 ||
          props.drift.length > 0 ||
          note.drifted > 0 ? (
            <Row label="Marks">
              <ul className="flex flex-col gap-1 text-sm">
                {note.cites ? (
                  <Mark glyph={<CitationGlyph className="text-edge-citation" />}>
                    Cites a source
                  </Mark>
                ) : null}
                {note.anchored ? (
                  <Mark glyph={<CodeGlyph className="text-edge-anchor" />}>Anchored to code</Mark>
                ) : null}
                {props.drift.length > 0 ? (
                  [...new Set(props.drift)].map((d) => (
                    <Mark key={d} glyph={<DriftGlyph drift={d} className={DRIFT_INK[d]} />}>
                      {driftLabel(d)}
                    </Mark>
                  ))
                ) : note.drifted > 0 ? (
                  <Mark glyph={<DriftGlyph drift="changed" className="text-drift-changed" />}>
                    {note.drifted === 1
                      ? 'A code anchor changed, is gone or is unresolved'
                      : `${String(note.drifted)} code anchors changed, are gone or are unresolved`}
                  </Mark>
                ) : null}
                {superseded > 0 ? (
                  <Mark glyph={<SupersededGlyph className="text-edge-supersedes" />}>
                    {superseded} superseded {superseded === 1 ? 'line' : 'lines'}
                  </Mark>
                ) : null}
              </ul>
            </Row>
          ) : null}
        </dl>
        {!props.lineFocused && props.relations.length > 0 ? (
          <section aria-labelledby="atlas-relations">
            <h3 id="atlas-relations" className="mb-2 text-xs text-fg-subtle uppercase">
              Relations
            </h3>
            <ul className="flex flex-col gap-1">
              {props.relations.map((r) => (
                <li key={`${r.text}\u0000${r.target.key}`}>
                  <button
                    type="button"
                    onClick={() => {
                      props.onSelect(r.target.key);
                    }}
                    className="flex min-h-7 w-full items-center gap-2 rounded-md px-2 text-left text-md hover:bg-surface-2"
                  >
                    <span className="font-mono text-mono text-edge-relation">
                      {r.text.slice(0, r.text.indexOf(' '))}
                    </span>
                    <span className="truncate text-fg">{r.target.note.title}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {!props.lineFocused && props.lineMarks && props.lineMarks.length > 0 ? (
          <section
            aria-labelledby="atlas-legend"
            className="rounded-lg border border-line p-3 text-sm text-fg-muted"
          >
            <h3 id="atlas-legend" className="mb-2 text-xs text-fg-subtle uppercase">
              Line marks on the map
            </h3>
            <p>Circle human, diamond AI, hexagon AI for a person.</p>
            <p>
              Solid stated, ring with a core inferred, dashed ring hunch. Struck through:
              superseded. Corners: anchored to code.
            </p>
          </section>
        ) : null}
      </div>
      <footer className="flex flex-col gap-2 border-t border-line p-4">
        <Button variant="primary" onClick={props.onOpen} className="justify-between">
          <span className="flex items-center gap-2">
            <OpenIcon size={16} />
            Open in Inspector
          </span>
          <Kbd>Enter</Kbd>
        </Button>
        <div className={props.lineFocused ? 'hidden' : 'flex flex-col gap-2'}>
          <Button
            className="justify-start"
            aria-pressed={props.neighbourhood}
            onClick={props.onNeighbourhood}
          >
            <FocusIcon size={16} />
            {props.neighbourhood ? 'Leave the neighbourhood' : 'Focus the neighbourhood'}
          </Button>
          <Button
            className="justify-start aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle"
            aria-disabled={reason !== null || undefined}
            aria-describedby={reason !== null ? 'atlas-write-reason' : undefined}
            onClick={() => {
              if (reason === null) props.onNewObservation();
            }}
          >
            New observation
          </Button>
        </div>
        {!props.lineFocused && reason !== null ? (
          <p id="atlas-write-reason" className="text-sm text-fg-muted">
            {reason}
          </p>
        ) : null}
      </footer>
    </aside>
  );
}
