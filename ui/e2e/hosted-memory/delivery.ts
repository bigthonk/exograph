// What was seen of one write on its way from the agent's answer to the screen, and what
// that says when something is missing. The map shows a write in two ways that fail apart:
// its data (the note, its lines and links) and its animation (a pulse, a growth mark). A
// journey that only looked for one of them could not say which was lost.

/** When each thing was first seen, in ms on this machine's clock; null when it never was. */
export interface Sighting {
  /** The writer had read the answer to its `note_append`. */
  answered: number;
  /** The server's index answered a reader with the line. */
  indexed: number | null;
  /** The open view held the write in its document. */
  shown: number | null;
  /** The map painted something for it. */
  animated: number | null;
}

export type Verdict = 'arrived' | 'not indexed' | 'data missing' | 'animation missing';

/** Names the first thing that is missing. Data comes first: an animation is no memory. */
export function verdict(seen: Sighting): Verdict {
  if (seen.indexed === null) return 'not indexed';
  if (seen.shown === null) return 'data missing';
  return seen.animated === null ? 'animation missing' : 'arrived';
}

/** The two halves of the wait, measured apart. */
export interface Timing {
  appendToIndex: number;
  indexToView: number;
}

/**
 * The index is asked again and again, so `indexed` is late by up to one asking: the first
 * half is at most that much too long, and the second at most that much too short, which
 * can take it below zero when the page asked in between.
 */
export function timing(seen: Sighting): Timing {
  if (seen.indexed === null || seen.shown === null) {
    throw new Error(`no timing for a write that did not arrive: ${verdict(seen)}`);
  }
  return {
    appendToIndex: seen.indexed - seen.answered,
    indexToView: seen.shown - seen.indexed,
  };
}
