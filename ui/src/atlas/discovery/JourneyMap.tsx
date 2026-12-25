// The route drawn over the map. Decorative to assistive technology, as the map is
// (design spec 7): the panel beside it says all of it in words.

import { useSyncExternalStore } from 'react';

import { BADGE, arrowhead, curveBetween, placeNames, toScreen, type ScreenPoint } from './geometry';
import { DASH, lineColour, shownLink } from './line';
import type { JourneyPlayer } from './player';
import { placeKey, placeOf, stopsOf, type Leg, type Route } from './route';
import type { Step, View } from './steps';
import type { JourneyMapInput, JourneyPlace } from './types';
import { STATUS_WORD } from './words';

/** On the last step every stop is named, unless there are more than fit beside each other. */
const NAMED_STOPS = 6;

/** The legs drawn at a step: those already travelled, and the one being drawn. */
function legsAt(step: Step, route: Route): readonly Leg[] {
  if ('leg' in step) return route.legs.slice(0, step.index + 1);
  return step.id === 'route' ? route.legs : [];
}

function namedAt(step: Step, route: Route): JourneyPlace[] {
  const ideas = [placeOf(route.from), placeOf(route.to)];
  if ('leg' in step) return [...ideas, step.leg.from, step.leg.to];
  const stops = stopsOf(route);
  return step.id === 'route' && stops.length <= NAMED_STOPS ? [...ideas, ...stops] : ideas;
}

function LegLine({
  leg,
  a,
  b,
  drawn,
  current,
}: {
  leg: Leg;
  a: ScreenPoint;
  b: ScreenPoint;
  drawn: number;
  current: boolean;
}) {
  const curve = curveBetween(a, b);
  const link = shownLink(leg);
  const established = leg.status === 'established';
  const head = link && placeKey(link.to) === placeKey(leg.from) ? curve.start : curve.end;
  return (
    <g
      className={lineColour(leg)}
      data-leg={leg.status}
      opacity={established && drawn > 0 ? 1 : drawn}
    >
      <path
        d={curve.d}
        fill="none"
        stroke="currentColor"
        strokeWidth={current ? 3 : 2}
        strokeLinecap="round"
        {...(established
          ? { pathLength: 1, strokeDasharray: 1, strokeDashoffset: 1 - drawn }
          : { strokeDasharray: DASH[leg.status] })}
      />
      {link && drawn === 1 ? <path d={arrowhead(head)} fill="currentColor" /> : null}
      {established ? null : (
        <g transform={`translate(${curve.mid.x} ${curve.mid.y})`}>
          <circle r={BADGE} className="fill-surface" stroke="currentColor" strokeWidth={1.5} />
          <text
            y={5}
            textAnchor="middle"
            fill="currentColor"
            className="text-md font-medium select-none"
          >
            {leg.status === 'gap' ? '?' : '!'}
          </text>
          {current ? (
            <text
              y={28}
              textAnchor="middle"
              className="fill-fg stroke-land text-sm font-medium [paint-order:stroke]"
              strokeWidth={4}
            >
              {STATUS_WORD[leg.status]}
            </text>
          ) : null}
        </g>
      )}
    </g>
  );
}

export function JourneyMap({
  player,
  route,
  step,
  map,
  view,
}: {
  player: JourneyPlayer;
  route: Route;
  step: Step;
  map: JourneyMapInput;
  view: View;
}) {
  const { camera, drawn } = useSyncExternalStore(player.subscribe, player.getShot);
  if (step.id === 'overview') return null;
  // What the panel covers is no place for a name.
  const room = { width: view.width - view.inset.right, height: view.height - view.inset.bottom };

  const at = (place: JourneyPlace): ScreenPoint | null => {
    const point = map.locate(place);
    return point && toScreen(point, camera, view);
  };
  const legs = legsAt(step, route);
  const ideas = [placeOf(route.from), placeOf(route.to)];
  const ideaKeys = new Set(ideas.map(placeKey));
  const marks = new Map(
    [...ideas, ...legs.flatMap((leg) => [leg.from, leg.to])].map((p) => [placeKey(p), p]),
  );
  // The two ideas and the ends of the step in view are always named.
  const needed = new Set([
    ...ideaKeys,
    ...('leg' in step ? [placeKey(step.leg.from), placeKey(step.leg.to)] : []),
  ]);
  const names = [...new Map(namedAt(step, route).map((p) => [placeKey(p), p])).values()].flatMap(
    (place) => {
      const point = at(place);
      const inside =
        point && point.x >= 0 && point.y >= 0 && point.x <= room.width && point.y <= room.height;
      return inside
        ? [{ place, point, title: place.title, needed: needed.has(placeKey(place)) }]
        : [];
    },
  );
  const badges = legs.flatMap((leg) => {
    const a = at(leg.from);
    const b = at(leg.to);
    return a && b && leg.status !== 'established' ? [{ ...curveBetween(a, b).mid, r: BADGE }] : [];
  });
  const spots = placeNames(
    names,
    [...badges, ...[...marks.values()].flatMap((p) => at(p) ?? [])],
    room,
  );
  return (
    <div
      aria-hidden="true"
      data-testid="journey-map"
      className="pointer-events-none absolute inset-0 overflow-hidden"
    >
      <svg width="100%" height="100%" className="absolute inset-0">
        {legs.map((leg) => {
          const a = at(leg.from);
          const b = at(leg.to);
          if (!a || !b) return null;
          const current = 'leg' in step && step.leg === leg;
          return (
            <LegLine
              key={leg.id}
              leg={leg}
              a={a}
              b={b}
              current={current}
              drawn={current ? drawn : 1}
            />
          );
        })}
        {[...marks].map(([key, place]) => {
          const point = at(place);
          if (!point) return null;
          const idea = ideaKeys.has(key);
          return (
            <circle
              key={key}
              cx={point.x}
              cy={point.y}
              r={point.r + (idea ? 3 : 1)}
              fill="none"
              stroke="currentColor"
              strokeWidth={idea ? 3 : 1.5}
              className={idea ? 'text-accent' : 'text-fg'}
            />
          );
        })}
      </svg>
      {names.map(({ place }, i) => {
        const spot = spots[i];
        return spot ? (
          <span
            key={placeKey(place)}
            className="absolute w-max max-w-44 -translate-x-1/2 truncate rounded-sm border border-line bg-surface px-2 text-sm text-fg shadow-sm"
            style={{ left: spot.x, top: spot.y }}
          >
            {place.title}
          </span>
        ) : null;
      })}
    </div>
  );
}
