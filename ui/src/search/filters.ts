// Client filters of design spec section 8.2. The server's search has no provenance,
// drift or defect argument; the page asks for notes at detailed and filters here.

import type { Hit, NoteLoc } from '../api/generated';
import { asOfDay } from '../atlas/day';
import { replacedCount } from '../provenance/model';
import { currentDay, replacedLater } from '../provenance/plain';
import { hasClientFilter, type SearchState } from './grammar';

function isNoteHit(hit: Hit): boolean {
  return hit.scope === 'notes' && 'note' in hit.loc;
}

function isDefect(hit: Hit): boolean {
  const line = hit.line;
  if (!line) return false;
  if (line.provenance === null) return true;
  return line.sources.length === 0 && line.anchors.length === 0 && !line.unsourced;
}

function isDrifted(hit: Hit): boolean {
  return (hit.line?.anchors ?? []).some((anchor) => anchor.drift !== 'none');
}

/** The same list can occur twice on a detailed hit. A byte cap can shorten either copy. */
export function hitReplacements(hit: Hit): NoteLoc[] {
  const by = hit.superseded_by ?? [];
  const onLine = hit.line?.superseded_by ?? [];
  return by.length >= onLine.length ? by : onLine;
}

/**
 * The day a list of hits is marked for: that of `asOf`, or today when it is empty. Undefined
 * when `asOf` names a commit, whose day is not known here.
 */
export function hitsDay(hits: readonly Hit[], asOf: string): string | undefined {
  if (asOf !== '') return asOfDay(asOf) ?? undefined;
  return currentDay(hits.map((hit) => hit.line?.written));
}

/**
 * Whether the line of a hit had been replaced by `day` (`hitsDay`), and if not, the first
 * day it will be. A hit does not say when its replacement starts. The end of its line does,
 * unless that end is the line's own: then the replacement counts as started.
 */
export function hitReplaced(
  hit: Hit,
  day: string | undefined,
): { superseded: boolean; later: string | undefined } {
  const line = { valid: hit.line?.valid, superseded_by: hitReplacements(hit) };
  const known = { raw: hit.text?.[0] || undefined };
  return {
    superseded: replacedCount(line, day, known) > 0,
    later: day === undefined ? undefined : replacedLater(line, day, known),
  };
}

/** The filter follows the recorded replacements, those still to come as well. */
function isSuperseded(hit: Hit): boolean {
  return hitReplacements(hit).length > 0;
}

function isAnchored(hit: Hit): boolean {
  return (hit.line?.anchors.length ?? 0) > 0;
}

/** Whether one hit survives the client filters. Non-note hits drop when a line filter is on. */
export function hitMatches(hit: Hit, state: SearchState): boolean {
  if (!hasClientFilter(state)) return true;
  if (!isNoteHit(hit)) {
    return !(
      state.prov.length > 0 ||
      state.drift ||
      state.defect ||
      state.superseded ||
      state.anchored
    );
  }
  if (!hit.line) {
    // A note hit can carry superseded_by without a line. Other client filters need the line.
    if (state.prov.length > 0 || state.drift || state.defect || state.anchored) return false;
    return !state.superseded || isSuperseded(hit);
  }
  if (state.prov.length > 0) {
    const tag = hit.line.provenance;
    if (tag === null || !state.prov.includes(tag)) return false;
  }
  if (state.drift && !isDrifted(hit)) return false;
  if (state.defect && !isDefect(hit)) return false;
  if (state.superseded && !isSuperseded(hit)) return false;
  if (state.anchored && !isAnchored(hit)) return false;
  return true;
}

export function filterHits(hits: readonly Hit[], state: SearchState): Hit[] {
  return hits.filter((hit) => hitMatches(hit, state));
}

export { isDefect, isDrifted, isSuperseded, isAnchored };
