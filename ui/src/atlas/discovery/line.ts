// How each kind of step is drawn, on the map and beside its words. Shape says it, not
// only colour: established is a whole line, unconfirmed is dashed and an inferred gap is a
// row of dots, broken by a question mark.

import type { Leg, LegStatus, RouteLink } from './route';

export const DASH: Record<LegStatus, string | undefined> = {
  established: undefined,
  unconfirmed: '9 6',
  gap: '0.5 9',
};

const KIND_COLOUR: Record<RouteLink['kind'], string> = {
  relation: 'text-edge-relation',
  citation: 'text-edge-citation',
  anchor: 'text-edge-anchor',
  evidence: 'text-edge-evidence',
  supersedes: 'text-edge-supersedes',
};

/** The link the line stands for: an established one, if there is one. */
export function shownLink(leg: Leg): RouteLink | undefined {
  return leg.links.find((link) => link.doubts.length === 0) ?? leg.links[0];
}

export function lineColour(leg: Leg): string {
  const link = shownLink(leg);
  return link ? KIND_COLOUR[link.kind] : 'text-prov-inferred';
}
