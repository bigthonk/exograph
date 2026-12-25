// What the caller hands the recap player. The player reads nothing else: it calls no
// tool, and draws and names only what is in these lists.

/** A note at its place on the map, in any one coordinate system the caller likes. */
export interface RecapPlace {
  /** The note's stable id, the same wherever the note is named. */
  id: string;
  x: number;
  y: number;
  title?: string;
}

interface Change {
  /** The change's stable id, unique within its kind. A repeated one is played once. */
  id: string;
  /** When it was written: an ISO 8601 date and time with `Z` or an offset. */
  at: string;
  /** Who made it, as it should be shown. */
  contributor?: string;
}

/**
 * One addition of the night. A place is `null` when the viewer may not see the note, or
 * the map has none for it: the change is then counted, and neither drawn nor named.
 */
export type RecapChange =
  /** A note that was not there before. */
  | (Change & { kind: 'note'; place: RecapPlace | null })
  /** A line added to a note. */
  | (Change & { kind: 'observation'; place: RecapPlace | null })
  /** A link between two notes. */
  | (Change & { kind: 'edge'; from: RecapPlace | null; to: RecapPlace | null });

/**
 * The map around the changes, as it was before them or as it is now. What a change adds
 * is kept back until that change plays, so today's graph will do. An edge whose change
 * cannot be drawn is not drawn from here either.
 */
export interface RecapGraph {
  notes: readonly RecapPlace[];
  /** `id` is the id of the edge's change, for an edge that has one; the ends are note ids. */
  edges: ReadonlyArray<{ id: string; from: string; to: string }>;
}
