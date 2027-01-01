// Chips: provenance, author, drift, category and the superseded and pending marks. Each
// says its fact in words; the glyph and colour repeat it (design spec 3.6, 11). A chip
// has its own surface, so its colour pair is one the spec checked whatever row it sits
// in (a selected row is accent-soft).

import type { ReactNode } from 'react';

import type { Author, By, Provenance } from '../api/generated';
import { AuthorGlyph, DriftGlyph, ProvenanceGlyph, SupersededGlyph } from './glyphs';
import {
  actingFor,
  authorKindLabel,
  authorShape,
  driftLabel,
  driftWord,
  identityName,
  provenanceLabel,
  type DriftState,
} from './model';

const CHIP =
  'inline-flex min-h-6 max-w-full shrink-0 items-center gap-1 rounded-sm border border-line bg-surface px-2 py-1 text-sm leading-none whitespace-nowrap';

const PROVENANCE_COLOUR: Record<'stated' | 'inferred' | 'hunch' | 'none', string> = {
  stated: 'text-prov-stated',
  inferred: 'text-prov-inferred',
  hunch: 'text-prov-hunch',
  none: 'text-fg-muted',
};

/** `stated`, `inferred`, `hunch`, or `no provenance tag`, with its glyph. */
export function ProvenanceChip({ provenance }: { provenance: Provenance }) {
  return (
    <span
      className={`${CHIP} font-medium ${PROVENANCE_COLOUR[provenance ?? 'none']}`}
      data-provenance={provenance ?? 'none'}
    >
      <ProvenanceGlyph provenance={provenance} />
      {provenanceLabel(provenance)}
    </span>
  );
}

const AUTHOR_COLOUR: Record<Author['kind'], string> = {
  human: 'text-author-human',
  ai: 'text-author-ai',
  mixed: 'text-author-ai',
  unknown: 'text-fg-muted',
};

/**
 * The author of a line: its actor, its kind ("human" or "AI"), and "for <person>" when
 * an agent acted for one. The full chain is in the accessible name and the tooltip.
 */
export function AuthorChip({ author }: { author: Author | By }) {
  const principal = 'chain' in author ? actingFor(author) : undefined;
  const chain = 'chain' in author && author.chain.length > 1 ? author.chain : undefined;
  return (
    <span
      className={`${CHIP} text-fg`}
      title={chain ? chain.join(' → ') : author.actor}
      data-author-kind={author.kind}
    >
      <AuthorGlyph shape={authorShape(author)} className={AUTHOR_COLOUR[author.kind]} />
      <span className={`font-medium ${AUTHOR_COLOUR[author.kind]}`}>
        {authorKindLabel(author.kind)}
      </span>{' '}
      <span className="truncate">{identityName(author.actor)}</span>
      {principal ? (
        <>
          {' '}
          <span className="text-fg-muted">for {identityName(principal)}</span>
        </>
      ) : null}
      {chain ? <span className="sr-only">, chain {chain.join(', ')}</span> : null}
    </span>
  );
}

const DRIFT_COLOUR: Record<DriftState, string> = {
  none: 'text-drift-none',
  changed: 'text-drift-changed',
  gone: 'text-drift-gone',
  unresolved: 'text-drift-unresolved',
};

/** A code anchor's drift: unchanged, changed, gone or unresolved. */
export function DriftChip({ drift, compact = false }: { drift: DriftState; compact?: boolean }) {
  return (
    <span className={`${CHIP} font-medium ${DRIFT_COLOUR[drift]}`} data-drift={drift}>
      <DriftGlyph drift={drift} />
      {compact ? (
        <>
          <span aria-hidden="true">{driftWord(drift)}</span>
          <span className="sr-only">{driftLabel(drift)}</span>
        </>
      ) : (
        <span>
          <span className="sr-only">Code </span>
          {drift === 'none' ? 'anchor unchanged' : `anchor ${drift}`}
        </span>
      )}
    </span>
  );
}

/** A line's category as written: `[decision]`. */
export function CategoryTag({ category }: { category: string }) {
  return (
    <span className="inline-flex min-h-6 shrink-0 items-center rounded-sm bg-surface-2 px-2 font-mono text-mono text-fg-muted">
      [{category}]
    </span>
  );
}

/** "Superseded": later lines replace this one. */
export function SupersededMark({ count }: { count?: number }) {
  return (
    <span className={`${CHIP} text-edge-supersedes`} data-mark="superseded">
      <SupersededGlyph />
      superseded{count && count > 1 ? ` ×${count}` : ''}
    </span>
  );
}

/** A mark for a write the index has not caught up with yet (spec 8.4). */
export function PendingMark({ children }: { children: ReactNode }) {
  return (
    <span className={`${CHIP} border-dashed text-accent`} data-mark="pending">
      <span
        aria-hidden="true"
        className="size-2 rounded-full bg-accent motion-safe:animate-pulse"
      />
      {children}
    </span>
  );
}
