// What the journey says. The map repeats these words with lines; it never says more.

import type { Doubt, EvidenceState, Leg, LegStatus, Route, RouteLink } from './route';
import type { Step } from './steps';
import type { DatedNote, EvidenceLocator, Suggestion } from './types';

export const STATUS_WORD: Record<LegStatus, string> = {
  established: 'Established',
  unconfirmed: 'Unconfirmed',
  gap: 'Inferred gap',
};

export const DOUBT_TEXT: Record<Doubt, string> = {
  inferred: 'The line that says so is an inference nobody confirmed.',
  hunch: 'The line that says so is only a hunch.',
  changed: 'Its source changed after this was suggested. Check that it still holds.',
  'no-evidence': 'Nothing you can open shows it.',
};

export const EVIDENCE_TEXT: Record<EvidenceState, string> = {
  same: 'Unchanged',
  changed: 'Changed since',
  unchecked: 'Not checked for changes',
};

const DATE_WORD: Record<DatedNote['dateOf'], string> = {
  written: 'Written',
  observed: 'Observed',
  effective: 'In effect from',
};

export function dateText({ date, dateOf }: DatedNote): string {
  return `${DATE_WORD[dateOf]} ${date}`;
}

const VERB: Record<RouteLink['kind'], string> = {
  relation: 'relates to',
  citation: 'cites',
  anchor: 'points to the code of',
  evidence: 'was written after reading',
  supersedes: 'replaces',
};

function verb({ kind, name }: RouteLink): string {
  return kind === 'relation' && name ? name.replaceAll('_', ' ') : VERB[kind];
}

/** A link as a sentence, in the link's own direction, whichever way the journey goes. */
export function linkText(link: RouteLink): string {
  return `“${link.from.title}” ${verb(link)} “${link.to.title}”`;
}

export function legText(leg: Leg): string {
  return leg.links.length === 0
    ? `No link is shown between “${leg.from.title}” and “${leg.to.title}”`
    : leg.links.map(linkText).join(', and ');
}

function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** What the route is made of: "2 established links and 1 inferred gap". */
export function summary({ legs }: Route): string {
  const of = (status: LegStatus) => legs.filter((leg) => leg.status === status).length;
  const parts = [
    { n: of('established'), text: count(of('established'), 'established link') },
    { n: of('unconfirmed'), text: count(of('unconfirmed'), 'unconfirmed link') },
    { n: of('gap'), text: count(of('gap'), 'inferred gap') },
  ].flatMap(({ n, text }) => (n > 0 ? [text] : []));
  if (parts.length === 0) return 'Both ideas are in the same note. No link between them is shown.';
  const last = parts.pop() ?? '';
  return `${parts.length > 0 ? `${parts.join(', ')} and ${last}` : last}.`;
}

/** That they connect is said only of a route with steps, every one of them established. */
export function headline(route: Route): string {
  return route.legs.length > 0 && route.legs.every((leg) => leg.status === 'established')
    ? 'How these ideas connect'
    : 'A possible connection';
}

export function uncertaintyText({ uncertainty }: Suggestion): string {
  return `Uncertainty is ${uncertainty.level}. ${uncertainty.reason}`;
}

/** What a step shows, as the caption under the map says and announces it. */
export function stepText(step: Step, route: Route): string {
  const { from, to, legs } = route;
  if ('leg' in step) {
    const { leg, index } = step;
    return `Step ${index + 1} of ${legs.length}. ${STATUS_WORD[leg.status]}: ${legText(leg)}.`;
  }
  switch (step.id) {
    case 'ideas':
      return `The two ideas: “${from.title}”, ${dateText(from).toLowerCase()}, and “${to.title}”, ${dateText(to).toLowerCase()}.`;
    case 'route':
      return `The whole route: ${summary(route)}`;
    default:
      return `Overview. The journey goes from “${from.title}” to “${to.title}”.`;
  }
}

/** Where a piece of evidence is: its note and line, or its code and commit. */
export function locatorText({ loc }: EvidenceLocator): string {
  if ('note' in loc) {
    const line = loc.line_id ? ` #${loc.line_id}` : loc.lines ? ` line ${loc.lines[0]}` : '';
    return `${loc.vault} · ${loc.note}${line}`;
  }
  const commit = `@${loc.commit.slice(0, 12)}`;
  if (!('path' in loc)) return `${loc.repo}${commit}`;
  const part = loc.symbol ? `#${loc.symbol}` : loc.lines ? `#L${loc.lines[0]}` : '';
  return `${loc.repo}/${loc.path}${part}${commit}`;
}
