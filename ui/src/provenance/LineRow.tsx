// One observation line, as every list of lines shows it (design spec 8.3): its
// category, its words with `code://` anchors as plain text, its provenance and author
// chips, its written and observation dates, and its superseded, drift and pending
// marks. It holds no link or button, so it can sit inside a listbox option (spec 11).

import type { ReactNode } from 'react';

import type { NoteLoc, ObsLine } from '../api/generated';
import { AuthorChip, CategoryTag, DriftChip, ProvenanceChip, SupersededMark } from './chips';
import { CitationGlyph, CodeGlyph } from './glyphs';
import { isDefect, parseLine, replacedCount, textParts, worstDrift } from './model';

/** A line's words: anchors set in the anchor colour, wiki links in the accent colour. */
export function LineText({ text, struck = false }: { text: string; struck?: boolean }) {
  return (
    <span
      className={`font-mono text-mono break-words text-fg ${struck ? 'line-through decoration-fg-subtle' : ''}`}
    >
      {textParts(text).map((part, i) =>
        part.kind === 'text' ? (
          <span key={i}>{part.text}</span>
        ) : (
          <span
            key={i}
            className={part.kind === 'anchor' ? 'break-all text-edge-anchor' : 'text-accent'}
          >
            {part.text}
          </span>
        ),
      )}
    </span>
  );
}

export function LineRow({
  line,
  raw,
  marks,
  showCategory = true,
  wordsFirst = false,
  asOf,
  startOf,
}: {
  line: ObsLine;
  /** The line as the file holds it; its words are shown without the tokens chips repeat. */
  raw: string | undefined;
  /** More marks after the line's own, such as "Appended (indexing…)". */
  marks?: ReactNode;
  showCategory?: boolean;
  /** Puts the line's words above its chips, where little of the row may be in sight. */
  wordsFirst?: boolean;
  /**
   * The day the view shows, today for now: a line replaced after it is not marked replaced.
   * Without a day, every recorded replacement counts.
   */
  asOf?: string | undefined;
  /** When a replacing line starts to hold, where the caller knows it (`replacedCount`). */
  startOf?: ((loc: NoteLoc) => string | undefined) | undefined;
}) {
  const parsed = raw === undefined ? undefined : parseLine(raw);
  const superseded = replacedCount(line, asOf, { raw, startOf });
  const drift = worstDrift(line.anchors);
  const defect = isDefect(line);
  const replaces = line.pointers.filter((p) => p.type === 'supersedes');
  const words = (
    <p className="min-w-0">
      {parsed ? (
        <LineText text={parsed.body} struck={superseded > 0} />
      ) : (
        <span className="text-md text-fg-subtle italic">The text of this line was not read.</span>
      )}
    </p>
  );
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {wordsFirst ? words : null}
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {showCategory ? <CategoryTag category={line.category} /> : null}
        <ProvenanceChip provenance={line.provenance} />
        <AuthorChip author={line.author} />
        {superseded > 0 ? <SupersededMark count={superseded} /> : null}
        {drift && drift !== 'none' ? <DriftChip drift={drift} compact /> : null}
        {defect ? (
          <span className="inline-flex min-h-6 items-center rounded-sm border border-warning bg-warning-soft px-2 text-sm font-medium text-warning">
            defect
          </span>
        ) : null}
        {marks}
      </div>
      {wordsFirst ? null : words}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-fg-muted tabular-nums">
        {line.written ? <span>written {line.written}</span> : null}
        {line.date ? <span>observed {line.date}</span> : null}
        {line.sources.length > 0 ? (
          <span className="inline-flex items-center gap-1">
            <CitationGlyph className="text-edge-citation" />
            {line.sources.length === 1 ? '1 source' : `${line.sources.length} sources`}
          </span>
        ) : null}
        {line.anchors.length > 0 ? (
          <span className="inline-flex items-center gap-1">
            <CodeGlyph className="text-edge-anchor" />
            {line.anchors.length === 1 ? '1 code anchor' : `${line.anchors.length} code anchors`}
          </span>
        ) : null}
        {line.unsourced !== undefined ? <span>unsourced: {line.unsourced}</span> : null}
        {replaces.map((p) => (
          <span key={p.line_id} className="font-mono text-mono">
            replaces #{p.line_id}
            {p.resolved ? '' : ' (unresolved)'}
          </span>
        ))}
      </div>
    </div>
  );
}
