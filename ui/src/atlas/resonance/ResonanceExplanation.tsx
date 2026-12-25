// Why a claim is reinforced, without motion: each separate origin with the lines that lead
// to it, then the lines that were not counted and why. Every line links to its note.

import { Fragment, useId, useState, type ReactElement } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import {
  anchorFor,
  CitationGlyph,
  codeReaderHref,
  CodeGlyph,
  identityName,
  inspectHref,
  inspectLineHref,
  LINK,
} from '../../provenance';
import { isNamed } from '../../provenance/plain';
import { lineKey, type LineId, type OriginPlace, type Reaction, type Resonance } from './classify';
import {
  gapTexts,
  GROUPS,
  headline,
  lineName,
  LIMITS,
  originNote,
  placeName,
  reason,
  unchanged,
} from './words';

/** A burst can hold hundreds of lines: this many show until the rest are asked for. */
const FIRST = 5;

function Capped({ items, what }: { items: readonly ReactElement[]; what: string }) {
  const [all, setAll] = useState(false);
  const id = useId();
  return (
    <>
      <ul id={id} className="flex flex-col gap-2">
        {items.slice(0, all ? undefined : FIRST).map((item, i) => (
          <li key={item.key ?? i} className="min-w-0 break-words">
            {item}
          </li>
        ))}
      </ul>
      {items.length > FIRST ? (
        <Button
          variant="ghost"
          className="mt-1"
          aria-expanded={all}
          aria-controls={id}
          onClick={() => {
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show all ${items.length}`} <span className="sr-only">{what}</span>
        </Button>
      ) : null}
    </>
  );
}

function LineLink({ resonance, at }: { resonance: Resonance; at: LineId }) {
  const author = resonance.lines.get(lineKey(at))?.line.author;
  return (
    <>
      <Link to={inspectLineHref(at, resonance.asOf)} className={LINK}>
        {lineName(resonance, at)}
      </Link>
      {author && isNamed(author) ? (
        <span className="text-fg-muted"> by {identityName(author.actor)}</span>
      ) : null}
    </>
  );
}

function PlaceLink({ place, asOf }: { place: OriginPlace; asOf: string | undefined }) {
  const name = placeName(place);
  // The inspector has no page for a whole commit.
  if (!('note' in place || 'path' in place)) return <span>{name}</span>;
  const to =
    'note' in place
      ? inspectHref({ vault: place.vault, note: place.note, as_of: asOf })
      : codeReaderHref(anchorFor(place), asOf);
  return (
    <Link to={to} className={LINK}>
      {name}
    </Link>
  );
}

function Path({ resonance, path }: { resonance: Resonance; path: readonly LineId[] }) {
  if (path.length === 0) return <>The claim cites it.</>;
  return (
    <>
      {path.map((at, i) => (
        <Fragment key={lineKey(at)}>
          {i > 0 ? <span className="text-fg-muted">, which cites </span> : null}
          <LineLink resonance={resonance} at={at} />
        </Fragment>
      ))}
    </>
  );
}

function Counted({ resonance, reaction }: { resonance: Resonance; reaction: Reaction }) {
  const notes = [...(reaction.standing ? [reaction.standing] : []), ...gapTexts(reaction.gaps)];
  return (
    <>
      <LineLink resonance={resonance} at={reaction.at} />
      {notes.map((note) => (
        <span key={note} className="block text-sm text-fg-muted">
          {note}
        </span>
      ))}
    </>
  );
}

export function ResonanceExplanation({ resonance, id }: { resonance: Resonance; id?: string }) {
  const title = useId();
  const { origins, reactions, asOf } = resonance;
  const mark = unchanged(resonance);
  const own = gapTexts([
    ...resonance.gaps,
    ...reactions.filter((r) => r.state === 'independent').flatMap((r) => r.gaps),
  ]);
  return (
    <section id={id} aria-labelledby={title} className="flex flex-col gap-4 text-md text-fg">
      <div className="flex flex-col gap-1">
        <h3 id={title} className="text-lg font-medium">
          {headline(resonance)}
        </h3>
        <p>{reason(resonance)}</p>
        {mark ? <p className="text-fg-muted">{mark}</p> : null}
      </div>
      {origins.length > 0 ? (
        <ol aria-label="Origins" className="flex flex-col gap-3">
          {origins.map((origin, n) => {
            const note = originNote(origin);
            const code = origin.places.some((place) => !('note' in place));
            return (
              <li key={origin.key} className="border-l border-line-control pl-3">
                <p className="flex min-w-0 items-baseline gap-2 font-medium">
                  {code ? (
                    <CodeGlyph className="self-center text-edge-anchor" />
                  ) : (
                    <CitationGlyph className="self-center text-edge-citation" />
                  )}
                  <span className="min-w-0 break-words">
                    {origin.places.map((place, i) => (
                      <Fragment key={JSON.stringify(place)}>
                        {i > 0 ? <span className="font-normal">, the same text as </span> : null}
                        <PlaceLink place={place} asOf={asOf} />
                      </Fragment>
                    ))}
                  </span>
                </p>
                {note ? <p className="mt-1 text-sm text-warning">{note}</p> : null}
                <div className="mt-1">
                  <Capped
                    what={`lines that lead to origin ${n + 1}`}
                    items={origin.paths.map((path) => (
                      <Path key={path.map(lineKey).join()} resonance={resonance} path={path} />
                    ))}
                  />
                </div>
              </li>
            );
          })}
        </ol>
      ) : null}
      {GROUPS.map(({ state, title: name, note }) => {
        const group = reactions.filter((reaction) => reaction.state === state);
        return group.length === 0 ? null : (
          <div key={state} role="group" aria-label={name} data-state={state}>
            <h4 className="font-medium">
              {name} <span className="font-normal text-fg-muted tabular-nums">{group.length}</span>
            </h4>
            <p className="mb-2 text-sm text-fg-muted">{note}</p>
            <Capped
              what={`lines under ${name}`}
              items={group.map((reaction) => (
                <Counted key={lineKey(reaction.at)} resonance={resonance} reaction={reaction} />
              ))}
            />
          </div>
        );
      })}
      {own.length > 0 ? (
        <div role="group" aria-label="Not followed" className="text-sm text-fg-muted">
          <p>There may be more behind the claim or the lines counted above:</p>
          <ul className="list-disc pl-5">
            {own.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <p className="text-sm text-fg-muted">{LIMITS}</p>
    </section>
  );
}
