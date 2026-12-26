import { Link } from 'react-router';

import type { Hit } from '../api/generated';
import { markParts } from './highlight';
import type { RepositoryNames } from '../atlas/code/names';
import { hitPlace, hitTitle, inspectHref, isReadableHit } from './loc';
import { hitReplaced, isDefect, isDrifted } from './filters';
import type { Mode } from './grammar';

export function HitRow({
  hit,
  query,
  mode,
  asOf,
  day,
  active,
  id,
  names,
  rank,
  onOpenCode,
  onOpenNote,
}: {
  hit: Hit;
  query: string;
  mode: Mode;
  asOf: string;
  /** The day the hits are marked for (`hitsDay`). */
  day: string | undefined;
  active: boolean;
  id: string;
  names: RepositoryNames;
  /** Its place among all hits, shown where they are not listed in that order. */
  rank?: number | undefined;
  onOpenCode: (hit: Hit) => void;
  onOpenNote: (hit: Hit) => void;
}) {
  const href = inspectHref(hit, asOf);
  const snippet = (hit.text ?? []).join('\n') || hit.signature || hit.commit?.subject || '';
  const line = hit.line;
  const authorKind = line?.author.kind ?? hit.by?.kind;
  const provenance = line ? (line.provenance ?? 'no provenance tag') : null;
  const drifted = isDrifted(hit);
  const defect = isDefect(hit);
  const { superseded, later } = hitReplaced(hit, day);
  const body = (
    <>
      <div className="flex flex-wrap items-baseline gap-2">
        {rank === undefined ? null : (
          <span className="text-sm text-fg-muted tabular-nums">Hit {String(rank)}</span>
        )}
        <span className="rounded-sm bg-surface-2 px-2 py-1 text-xs text-fg-muted uppercase">
          {hit.scope}
        </span>
        <span className="text-md font-medium text-fg">{hitTitle(hit)}</span>
        {isReadableHit(hit) ? (
          <span title={hit.loc.repo} className="text-sm text-fg-muted">
            {names.of(hit.loc.repo)}
          </span>
        ) : (
          <span className="text-sm wrap-anywhere text-fg-muted">{hitPlace(hit)}</span>
        )}
      </div>
      {snippet ? (
        <p className="mt-1 font-mono text-mono text-fg">
          {markParts(snippet, query, mode, hit.scope).map((part, index) =>
            part.hit ? (
              <mark key={index} className="rounded-sm bg-mark-bg text-mark-fg">
                {part.text}
              </mark>
            ) : (
              <span key={index}>{part.text}</span>
            ),
          )}
        </p>
      ) : null}
      <div className="mt-1 flex flex-wrap gap-2 text-sm text-fg-muted">
        {provenance ? (
          <span className={provClass(line?.provenance ?? null)}>{provenance}</span>
        ) : null}
        {authorKind ? (
          <span className={authorKind === 'human' ? 'text-author-human' : 'text-author-ai'}>
            {authorKind === 'ai' ? 'AI' : authorKind}
            {line?.author.actor ? ` ${line.author.actor.replace(/^(person|agent):/, '')}` : ''}
          </span>
        ) : null}
        {drifted ? <span className="text-warning">drift {driftLabel(hit)}</span> : null}
        {defect ? <span className="text-warning">defect</span> : null}
        {superseded ? <span>superseded</span> : null}
        {later && !asOf ? <span>{`Will be replaced from ${later}`}</span> : null}
      </div>
    </>
  );

  const className = `block min-h-10 rounded-md border px-3 py-2 ${
    active ? 'border-accent bg-accent-soft' : 'border-line bg-surface hover:bg-surface-2'
  }`;

  if (href) {
    return (
      <Link
        id={id}
        to={href}
        className={className}
        aria-current={active ? 'true' : undefined}
        onClick={(event) => {
          // Back returns to the result the focus was on. Not every browser puts it on a link
          // that is clicked, and Enter in the field opens this one from there.
          event.currentTarget.focus({ preventScroll: true });
          onOpenNote(hit);
        }}
      >
        {body}
      </Link>
    );
  }
  return (
    <a
      id={id}
      href="#code-reader"
      className={`${className} w-full text-left`}
      aria-current={active ? 'true' : undefined}
      onClick={(event) => {
        event.preventDefault();
        onOpenCode(hit);
      }}
    >
      {body}
    </a>
  );
}

function provClass(provenance: 'stated' | 'inferred' | 'hunch' | null): string {
  if (provenance === 'stated') return 'text-prov-stated';
  if (provenance === 'inferred') return 'text-prov-inferred';
  if (provenance === 'hunch') return 'text-prov-hunch';
  return 'text-fg-muted';
}

function driftLabel(hit: Hit): string {
  const kinds = (hit.line?.anchors ?? [])
    .map((anchor) => anchor.drift)
    .filter((drift) => drift !== 'none');
  return kinds[0] ?? 'changed';
}
