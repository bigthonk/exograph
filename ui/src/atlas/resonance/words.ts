// What a classification says, in plain words. Each sentence restates what the records
// hold: none says that a claim is true, or that two origins are independent in fact.

import { lineBody, provenanceLabel, shortOid } from '../../provenance';
import { driftText } from '../../provenance/plain';
import {
  lineKey,
  type GapReason,
  type LineId,
  type Origin,
  type OriginPlace,
  type ReactionState,
  type Resonance,
} from './classify';

/** The one line a mark is named by. */
export function headline({ status, origins, reinforced, loaded }: Resonance): string {
  if (status === 'unread') return 'Support not loaded';
  if (status === 'not-current') return 'No longer current';
  const n = origins.length;
  const found = reinforced
    ? `Reinforced by ${n} separate origins`
    : n === 1
      ? 'One recorded origin'
      : 'No recorded origin';
  return loaded ? found : `${found} so far`;
}

/** What a screen reader hears when the ink plays: only what came, so it is said once. */
export function announcement(origins: readonly Origin[]): string {
  const names = origins.flatMap(({ places }) => places.slice(0, 1).map(placeName));
  return names.length > 0 ? `New separate evidence for this claim: ${names.join(', ')}.` : '';
}

/** Why the claim counts as reinforced, or does not. */
export function reason(resonance: Resonance): string {
  const { status, standing, origins, reinforced } = resonance;
  if (status === 'unread') return 'The claim itself has not been read here.';
  if (status === 'not-current') return `${standing ?? ''} Nothing reinforces it now.`.trim();
  if (reinforced) {
    return `The citations behind this claim end at ${origins.length} separate places. Lines that share one count once.`;
  }
  return origins.length === 1
    ? 'Every citation that could be followed ends at the same place, so nothing separate backs this claim.'
    : 'No citation behind this claim could be followed to a source, code or a commit.';
}

/** That a reinforced claim is still what its writer made it. */
export function unchanged(resonance: Resonance): string | undefined {
  const line = resonance.lines.get(lineKey(resonance.claim))?.line;
  if (!line) return undefined;
  return `The note is unchanged. Its writer’s mark on this claim still reads: ${provenanceLabel(line.provenance)}.`;
}

export const LIMITS =
  'This counts what the notes cite, as far as you can read it. It does not show that the claim is true, or that one source did not draw on another.';

/** The groups the explanation lists, in order. `independent` lines stand under their origin. */
export const GROUPS: ReadonlyArray<{ state: ReactionState; title: string; note: string }> = [
  {
    state: 'contradiction',
    title: 'Contradict the claim',
    note: 'They do not lower the number of origins. Weigh them yourself.',
  },
  {
    state: 'repeated',
    title: 'Repeat a counted origin',
    note: 'They lead only to origins listed above, so they add nothing.',
  },
  {
    state: 'endorsement',
    title: 'Agree without a source',
    note: 'They endorse the claim and cite nothing, so they are no evidence.',
  },
  {
    state: 'uncertain',
    title: 'Origin uncertain',
    note: 'They bring no new origin that could be followed, so they are not counted.',
  },
  {
    state: 'not-current',
    title: 'No longer count',
    note: 'They were replaced, ended or removed, or have not started yet.',
  },
];

const GAPS: Record<GapReason, string> = {
  unread: 'A cited note is not loaded here.',
  unlinked: 'Not every citation is loaded here.',
  // Not which one: the name may be of something kept from this reader.
  unresolved: 'Cites something that cannot be opened here: it is missing, or not shared with you.',
  ambiguous: 'Cites a whole note that holds several observations.',
  'no-origin': 'Leads to a line that cites nothing.',
  circular: 'The citations lead back round in a circle.',
  'not-current': 'Relies on a line that no longer holds.',
  contradicts: 'Relies on a line that contradicts the claim.',
};

/** The gaps of one trace, each reason once. */
export function gapTexts(gaps: ReadonlyArray<{ reason: GapReason }>): string[] {
  return [...new Set(gaps.map((gap) => GAPS[gap.reason]))];
}

/** A file name without its folders and `.md`. */
function fileName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}

export function placeName(place: OriginPlace): string {
  if ('note' in place) return fileName(place.note);
  return 'path' in place ? place.path : `commit ${shortOid(place.commit)} in ${place.repo}`;
}

/** What a reader should check about an origin: an edit since, or drifted code. */
export function originNote({ places, versions, drift }: Origin): string | undefined {
  if (drift === 'changed' || drift === 'gone') return driftText(drift);
  if (places.some((place) => 'note' in place) && versions.length > 1) {
    return 'This source was edited: the records name more than one version of it. It is one origin all the same.';
  }
  return undefined;
}

const MOST = 90;

/** A line as a link names it: its own words, shortened, or its note when they were not read. */
export function lineName({ lines }: Resonance, at: LineId): string {
  const raw = lines.get(lineKey(at))?.raw;
  const body = raw === undefined ? '' : lineBody(raw);
  if (body === '') return `Line ${at.line_id} of ${fileName(at.note)}`;
  const letters = Array.from(body);
  return letters.length > MOST ? `${letters.slice(0, MOST).join('').trimEnd()}…` : body;
}
