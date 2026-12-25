// The trails in words, for everyone who does not see them move: the newest steps, each
// with links to the notes and the code it names. It also names what the map cannot show.

import { useId } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { eventTime } from '../../live/format';
import { useRepositoryNames } from '../code/names';
import { codeHref } from '../code/place';
import type { FiringPlace } from '../firing';
import { inspectorHref } from '../url';
import { placeKey, type Linked, type Project, type TrailStep } from './types';

/** The Inspector for a note, the Atlas's code view for a repository. */
function hrefOf(place: FiringPlace): string | null {
  if (place.repo !== undefined) {
    return codeHref({ repo: place.repo, path: null, symbol: null, at: null });
  }
  if (place.vault === undefined || place.note === undefined) return null;
  return inspectorHref(place.vault, place.note, null);
}

/** Its path and vault, which no two notes share; a repository as the map calls it. */
function nameOf(place: FiringPlace, repoName: (id: string) => string): string {
  if (place.repo !== undefined) return repoName(place.repo);
  return place.note === undefined ? (place.vault ?? '') : `${place.note} in ${place.vault ?? ''}`;
}

const LOOKED: Record<string, string> = {
  read: 'Read',
  map: 'Looked over',
  symbol: 'Looked up a symbol in',
  history: 'Looked through the history of',
};

interface Line {
  words: string;
  places: FiringPlace[];
}

/** What a step says, a line for each group of its places. */
function linesOf(step: TrailStep, linked: Linked, project: Project): Line[] {
  const { kind, from } = step.pulse;
  const start = from ? placeKey(from) : null;
  const places = step.pulse.places.filter((place) => placeKey(place) !== start);
  switch (kind) {
    case 'hit':
      return [{ words: 'Search found', places }];
    case 'read':
      return [{ words: LOOKED[step.tool] ?? 'Looked at', places }];
    case 'write': {
      const count = step.lines ?? 0;
      return [{ words: count === 1 ? 'Wrote 1 line in' : `Wrote ${count} lines in`, places }];
    }
    case 'evidence':
      return [
        { words: 'Recorded evidence for the new lines in', places: from ? [from] : [] },
        { words: 'Evidence', places },
      ];
    case 'refused':
      // What was asked for is not said: the refusal may be about that very place.
      return [{ words: `The server refused ${step.tool}`, places: [] }];
    case 'traverse': {
      const shown = (place: FiringPlace) => project(place).state === 'shown';
      const joined = (place: FiringPlace) =>
        from !== undefined && shown(from) && shown(place) && linked(from, place);
      const direct = places.filter(joined);
      const others = places.filter((place) => !joined(place));
      const lines: Line[] = [
        from
          ? { words: 'Followed links from', places: [from] }
          : { words: 'Followed links', places: [] },
      ];
      if (direct.length > 0) lines.push({ words: 'Linked on this map', places: direct });
      if (others.length > 0) {
        lines.push({ words: 'Also reached, with no direct link on this map', places: others });
      }
      return lines;
    }
  }
}

function Places({ places, project }: { places: readonly FiringPlace[]; project: Project }) {
  const { of } = useRepositoryNames();
  const readable = places.filter((place) => project(place).state !== 'refused');
  const refused = places.length - readable.length;
  return (
    <>
      {readable.map((place, i) => {
        const href = hrefOf(place);
        return (
          <span key={placeKey(place)}>
            {i > 0 && ', '}
            {href ? (
              <Link to={href} className="font-medium text-accent underline underline-offset-2">
                {nameOf(place, of)}
              </Link>
            ) : (
              nameOf(place, of)
            )}
            {project(place).state === 'missing' && ' (not on this map)'}
          </span>
        );
      })}
      {refused > 0 &&
        `${readable.length > 0 ? ', and ' : ''}${refused} ${refused === 1 ? 'place' : 'places'} you may not read`}
    </>
  );
}

export function TrailText({
  steps,
  project,
  linked,
  onClear,
}: {
  steps: readonly TrailStep[];
  project: Project;
  linked: Linked;
  onClear: () => void;
}) {
  const title = useId();
  return (
    <section aria-labelledby={title} className="flex flex-col gap-2 text-md text-fg">
      <div className="flex items-center justify-between gap-2">
        <h2 id={title} className="font-medium">
          Observed calls
        </h2>
        {/* Not disabled when there is nothing: that would drop the focus of who pressed it. */}
        <Button variant="ghost" onClick={onClear}>
          Clear
        </Button>
      </div>
      <p className="text-fg-muted">
        Recorded calls and evidence, not the assistant&rsquo;s reasoning.
      </p>
      {steps.length === 0 ? (
        <p className="text-fg-muted">No calls to show yet.</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {steps.map((step) => (
            <li key={step.id}>
              <span className="text-fg-muted">
                {eventTime(step.time)} {step.actor}
                {step.source === 'replay' && ' (replay)'}
              </span>
              {linesOf(step, linked, project).map(({ words, places }) => (
                <p key={words}>
                  {words}
                  {places.length > 0 && ': '}
                  <Places places={places} project={project} />
                </p>
              ))}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
