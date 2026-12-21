// Line marks (design spec 8.1): how each observation line of the focused note is drawn
// above zoom 1.2. Shape is the author (circle human, diamond AI, hexagon AI acting for
// a person), fill is the provenance, a strike is a superseded line, and bracket
// corners mean the line is anchored to code.

import type { ObsLine } from '../api/generated';
import type { LineMark } from './render';

/** The shape of a line's author. */
export function markShape(line: Pick<ObsLine, 'author'>): LineMark['shape'] {
  const { kind, chain } = line.author;
  if (kind === 'human') return 'human';
  // An agent acting for a person: the chain starts with that person.
  return chain.length > 1 && chain[0]?.startsWith('person:') ? 'ai-for-person' : 'ai';
}

/**
 * The marks of a note's lines. `superseded` says whether a line was replaced on the day
 * shown (by default, whether anything replaces it now).
 */
export function lineMarksFromRead(
  lines: readonly ObsLine[],
  superseded: (line: ObsLine) => boolean = (line) => (line.superseded_by?.length ?? 0) > 0,
): LineMark[] {
  return lines.map((line) => ({
    shape: markShape(line),
    prov: line.provenance,
    superseded: superseded(line),
    anchored: line.anchors.length > 0,
  }));
}
