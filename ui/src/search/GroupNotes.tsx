// What a group of hits says under its first row: where it leads, who disagrees or corrects
// it, and how many more hits it holds (README.md).

import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { Link } from 'react-router';

import type { Hit } from '../api/generated';
import type { RepositoryNames } from '../atlas/code/names';
import type { GapReason, OriginPlace } from '../atlas/resonance/classify';
import { inspectHref, lineBody } from '../provenance';
import { isNoteLoc } from './loc';
import { placeKey, type GroupTie, type HitGroup, type HitOrigin, type TieKind } from './origins';

const LINK = 'text-accent underline underline-offset-2 hover:text-accent-hover';

/** What could not be followed. Never more than that: a name could be of something hidden. */
const GAPS: Record<GapReason | 'limit', string> = {
  unresolved: 'it cites something that is missing or not yours to open',
  limit: 'its records are too long to follow here',
  unread: 'a note it cites could not be read whole',
  unlinked: 'not every citation came with its place',
  ambiguous: 'it cites a whole note that holds several lines',
  'no-origin': 'it cites a line that cites nothing',
  circular: 'its citations lead back to themselves',
  'not-current': 'it cites a line that no longer holds',
  contradicts: 'it cites a line that contradicts it',
};

/** How much of the other line is told here. Its link opens the whole of it. */
const EXCERPT = 160;

/** What a line says, without its tokens and its pointers at other lines. */
function excerpt(raw: string): string {
  const said = lineBody(raw)
    .replace(/\[\[[^[\]]*#\^[0-9a-f]{12}\]\]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  const letters = Array.from(said);
  return letters.length > EXCERPT ? `${letters.slice(0, EXCERPT).join('').trimEnd()}…` : said;
}

function fileName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}

export function GroupNotes({
  group,
  hits,
  names,
  open,
  onToggle,
  onGoTo,
}: {
  group: HitGroup;
  hits: readonly Hit[];
  names: RepositoryNames;
  /** Whether all hits of the group are listed. */
  open: boolean;
  onToggle: () => void;
  /** Selects another of the hits. */
  onGoTo: (index: number) => void;
}) {
  const { origin, ties } = group;
  const rest = group.hits.length - 1;
  return (
    <div className="mt-1 flex flex-col items-start gap-1 px-3 text-sm wrap-anywhere text-fg-muted">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <OriginText origin={origin} names={names} />
        {rest > 0 ? (
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="min-h-8 rounded-sm border border-line-control bg-surface px-2 py-1 text-fg hover:bg-surface-2"
          >
            {open ? 'Hide' : 'Show'} {String(rest)} more {rest === 1 ? 'hit' : 'hits'} with this
            origin
          </button>
        ) : null}
      </div>
      {ties.length > 0 ? (
        <Named>
          {ties.map((tie) => (
            <TieText
              key={JSON.stringify([tie.kind, tie.by, tie.other])}
              tie={tie}
              size={group.hits.length}
              other={tie.hit === null ? undefined : hits[tie.hit]}
              onGoTo={onGoTo}
            />
          ))}
        </Named>
      ) : null}
      {(origin?.loose ?? []).map((kind) => (
        <p key={kind}>
          <Word kind={kind} /> recorded, but the line it is about is not named, missing or not yours
          to open.
        </p>
      ))}
      {origin?.untold ? <p>What contradicts or corrects it could not all be read.</p> : null}
    </div>
  );
}

/**
 * What names records. It goes while they are looked up again, and the focus that was on one
 * of its links goes to the row, which stays.
 */
function Named({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const here = ref.current;
    return () => {
      const row = here?.closest('li')?.firstElementChild;
      if (here?.contains(document.activeElement) && row instanceof HTMLElement) {
        row.focus({ preventScroll: true });
      }
    };
  }, []);
  return (
    <div ref={ref} className="contents">
      {children}
    </div>
  );
}

function OriginText({ origin, names }: { origin: HitOrigin | null; names: RepositoryNames }) {
  if (origin === null || origin.state === 'held') return <p>Origin not checked yet</p>;
  const places = (
    <Listed>
      {origin.places.map((place) => (
        <PlaceLink key={placeKey(place)} place={place} names={names} />
      ))}
    </Listed>
  );
  switch (origin.state) {
    case 'traced':
      return (
        <Named>
          <p>
            {origin.places.length === 1 ? 'Origin: ' : 'Origins: '}
            {places}
          </p>
        </Named>
      );
    case 'none':
      return <p>No origin recorded: the line cites nothing.</p>;
    case 'failed':
      return <p>Origin not known: its records could not be read.</p>;
    case 'gap':
      return (
        <Named>
          <p>
            Origin not fully known: {origin.gaps.map((gap) => GAPS[gap]).join('; ')}.
            {origin.places.length > 0 ? <> Found: {places}.</> : null}
          </p>
        </Named>
      );
    case 'apart':
      return null;
  }
}

function Listed({ children }: { children: ReactNode[] }) {
  return children.flatMap((child, index) => (index === 0 ? [child] : [', ', child]));
}

function PlaceLink({ place, names }: { place: OriginPlace; names: RepositoryNames }) {
  if ('note' in place) {
    return (
      <Link
        className={LINK}
        title={place.note}
        to={inspectHref({ vault: place.vault, note: place.note })}
      >
        {fileName(place.note)}
      </Link>
    );
  }
  const what = 'path' in place ? place.path : `commit ${place.commit.slice(0, 12)}`;
  return (
    <span title={place.repo}>
      {what} in {names.of(place.repo)}
    </span>
  );
}

function Word({ kind }: { kind: TieKind }) {
  return (
    <span className="font-medium text-warning">
      {kind === 'contradicts' ? 'Disagreement' : 'Correction'}
    </span>
  );
}

function TieText({
  tie,
  size,
  other,
  onGoTo,
}: {
  tie: GroupTie;
  size: number;
  other: Hit | undefined;
  onGoTo: (index: number) => void;
}) {
  const { hit } = tie;
  const raw = tie.text ?? (other && isNoteLoc(other.loc) ? other.text?.[0] : undefined);
  const text = raw && excerpt(raw);
  const name = fileName(tie.other.note);
  const line = (
    <>
      <Link
        className={LINK}
        title={tie.other.note}
        to={inspectHref({
          vault: tie.other.vault,
          note: tie.other.note,
          line: tie.other.line_id,
        })}
      >
        {name}
      </Link>
      {hit === null ? (
        ', not among these hits,'
      ) : (
        <>
          {' ('}
          <button
            type="button"
            className={LINK}
            onClick={() => {
              onGoTo(hit);
            }}
          >
            hit {String(hit + 1)}
          </button>
          )
        </>
      )}
    </>
  );
  const those = size === 1 ? 'this hit' : `${String(tie.of.length)} of these ${String(size)} hits`;
  const these = size === 1 ? 'this hit' : `these ${String(size)} hits`;
  const contradicts = tie.kind === 'contradicts';
  return (
    <p>
      <Word kind={tie.kind} />
      {': '}
      {tie.by === 'other' ? (
        <>
          {/* A correction can be of a later day, which the row of the line itself says. */}
          {line} {contradicts ? 'contradicts' : 'is recorded as replacing'} {those}
        </>
      ) : (
        <>
          {these}{' '}
          {contradicts
            ? size === 1
              ? 'contradicts'
              : 'contradict'
            : `${size === 1 ? 'is' : 'are'} recorded as replacing`}{' '}
          {line}
        </>
      )}
      {text ? <>: “{text}”</> : '.'}
    </p>
  );
}
