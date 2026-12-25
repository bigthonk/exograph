// The route from one idea to the other: which steps the graph shows, which it shows but
// somebody still has to confirm, and which are only guessed. Pure, so the map, the text
// and the tests read the same truth.

import type { Loc } from '../../api/generated';
import { noteKey } from '../layout';
import type {
  Access,
  CodePlace,
  DatedNote,
  EvidenceLocator,
  JourneyEdge,
  JourneyPlace,
  Suggestion,
} from './types';

/** What became of a piece of evidence since the suggestion was made. */
export type EvidenceState = 'same' | 'changed' | 'unchecked';

export interface CheckedEvidence extends EvidenceLocator {
  state: EvidenceState;
}

/** Why a link of the graph is not drawn as established. */
export type Doubt = 'inferred' | 'hunch' | 'changed' | 'no-evidence';

export interface RouteLink extends Omit<JourneyEdge, 'evidence'> {
  evidence: readonly CheckedEvidence[];
  doubts: readonly Doubt[];
}

/**
 * `established`: a link the graph has, with its evidence as it was. `unconfirmed`: a link
 * the graph has, in doubt. `gap`: no link at all, only the suggestion's own guess.
 */
export type LegStatus = 'established' | 'unconfirmed' | 'gap';

export interface Leg {
  id: string;
  from: JourneyPlace;
  to: JourneyPlace;
  status: LegStatus;
  /** Every link given between the two, none for a gap. */
  links: readonly RouteLink[];
}

export interface Route {
  from: DatedNote;
  to: DatedNote;
  /** Whether each idea's note changed since the suggestion was made. */
  fromState: EvidenceState;
  toState: EvidenceState;
  legs: readonly Leg[];
  evidence: readonly CheckedEvidence[];
}

export function isCode(place: JourneyPlace): place is CodePlace {
  return 'repo' in place;
}

/** Two places are one when they are the same note, or the same file. */
export function placeKey(place: JourneyPlace): string {
  return isCode(place)
    ? `code\u0000${place.repo}\u0000${place.path ?? ''}`
    : noteKey(place.vault, place.note);
}

/** The place on the map of one of the two ideas. */
export function placeOf(idea: DatedNote): JourneyPlace {
  return { vault: idea.loc.vault, note: idea.loc.note, title: idea.title };
}

function readable(access: Access, vault: string, note: string): boolean {
  return access.vaults.has(vault) && access.checksums?.get(noteKey(vault, note)) !== null;
}

function placeReadable(access: Access, place: JourneyPlace): boolean {
  // Code is open to every caller of a root (contract 7).
  return isCode(place) || readable(access, place.vault, place.note);
}

function noteState(access: Access, loc: Loc): EvidenceState {
  // Code and commits are pinned to a commit, which does not change under them.
  if (!('note' in loc)) return 'same';
  const now = access.checksums?.get(noteKey(loc.vault, loc.note));
  if (now == null) return 'unchecked';
  return now === loc.checksum ? 'same' : 'changed';
}

function check(access: Access, evidence: readonly EvidenceLocator[]): CheckedEvidence[] {
  return evidence.flatMap((item) => {
    const { loc, drift } = item;
    if ('note' in loc && !readable(access, loc.vault, loc.note)) return [];
    if (drift === undefined) return [{ ...item, state: noteState(access, loc) }];
    const state = drift === 'none' ? 'same' : drift === 'unresolved' ? 'unchecked' : 'changed';
    return [{ ...item, state }];
  });
}

function checkLink(access: Access, edge: JourneyEdge): RouteLink {
  const evidence = check(access, edge.evidence);
  const doubts: Doubt[] = [];
  if (edge.provenance === 'inferred' || edge.provenance === 'hunch') doubts.push(edge.provenance);
  if (evidence.length === 0) doubts.push('no-evidence');
  if (evidence.some((item) => item.state === 'changed')) doubts.push('changed');
  return { ...edge, evidence, doubts };
}

/** Whether an edge joins these two places, either way round. */
function joins(edge: JourneyEdge, a: string, b: string): boolean {
  const from = placeKey(edge.from);
  const to = placeKey(edge.to);
  return (from === a && to === b) || (from === b && to === a);
}

/**
 * The route of a suggestion for this viewer, or null when either idea is out of reach.
 *
 * A link with an end out of reach is left out before anything else is decided. The route
 * is then the one it would be had the link never been given, so a gap does not tell a
 * hidden note from no note.
 */
export function planRoute(suggestion: Suggestion, access: Access): Route | null {
  const { from, to } = suggestion;
  if (![from, to].every(({ loc }) => readable(access, loc.vault, loc.note))) return null;
  const edges = (suggestion.edges ?? []).filter(
    (edge) => placeReadable(access, edge.from) && placeReadable(access, edge.to),
  );
  const goal = placeOf(to);
  const goalKey = placeKey(goal);
  const legs: Leg[] = [];
  const ids = new Map<string, number>();
  const add = (a: JourneyPlace, b: JourneyPlace, links: readonly RouteLink[]) => {
    const pair = JSON.stringify([placeKey(a), placeKey(b)]);
    const seen = ids.get(pair) ?? 0;
    ids.set(pair, seen + 1);
    const status: LegStatus =
      links.length === 0
        ? 'gap'
        : links.some((link) => link.doubts.length === 0)
          ? 'established'
          : 'unconfirmed';
    legs.push({ id: `${pair}${seen}`, from: a, to: b, status, links });
  };

  let here = placeOf(from);
  // Two lines of one note start where they end, and may still have links to show.
  for (let i = 0; i < edges.length && (i === 0 || placeKey(here) !== goalKey);) {
    const first = edges[i];
    if (!first) break;
    const a = placeKey(first.from);
    const b = placeKey(first.to);
    // Links given one after the other between the same two places are one step.
    let end = i + 1;
    while (end < edges.length && joins(edges[end] ?? first, a, b)) end += 1;
    const links = edges.slice(i, end).map((edge) => checkLink(access, edge));
    const next = edges[end];
    i = end;
    let forward = a === placeKey(here);
    if (!forward && b !== placeKey(here)) {
      // It does not start where the last one ended. Come in at the end that lets it go on.
      const onward = next ? [placeKey(next.from), placeKey(next.to)] : [goalKey];
      forward = onward.includes(b) || !onward.includes(a);
      const entry = forward ? first.from : first.to;
      add(here, entry, []);
      here = entry;
      if (placeKey(entry) === goalKey) break;
    }
    const [start, stop] = forward ? [first.from, first.to] : [first.to, first.from];
    add(start, stop, links);
    here = stop;
  }
  if (placeKey(here) !== goalKey) add(here, goal, []);

  return {
    from,
    to,
    fromState: noteState(access, from.loc),
    toState: noteState(access, to.loc),
    legs,
    evidence: check(access, suggestion.evidence ?? []),
  };
}

/** Whether anything the suggestion was made from has changed since. */
export function hasChanged(route: Route): boolean {
  return (
    route.fromState === 'changed' ||
    route.toState === 'changed' ||
    route.evidence.some((item) => item.state === 'changed') ||
    route.legs.some((leg) =>
      leg.links.some((link) => link.evidence.some((item) => item.state === 'changed')),
    )
  );
}

/** Every place of the route in order, each once. */
export function stopsOf(route: Route): JourneyPlace[] {
  const stops = new Map<string, JourneyPlace>();
  const all = [
    placeOf(route.from),
    ...route.legs.flatMap((leg) => [leg.from, leg.to]),
    placeOf(route.to),
  ];
  for (const place of all) if (!stops.has(placeKey(place))) stops.set(placeKey(place), place);
  return [...stops.values()];
}
