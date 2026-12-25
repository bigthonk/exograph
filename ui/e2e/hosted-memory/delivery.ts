// What was seen of one write on its way from the agent's answer to the screen, and what
// that says when something is missing. The map shows a write in two ways that fail apart:
// its data (the note, its lines and links) and its animation (a pulse, or the growth of a new note). A
// journey that only looked for one of them could not say which was lost.

/** When each thing was first seen, in ms on this machine's clock; null when it never was. */
export interface Sighting {
  /** The writer sent its `note_append`. */
  sent: number;
  /** A reader that asks the index again and again was first answered with the write. */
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

/** The two halves of the wait, in ms, measured apart. */
export interface Timing {
  appendToIndex: number;
  indexToView: number;
}

/**
 * The first half includes the append itself. `indexed` is when a reader saw the write, not
 * when the index took it in, which was earlier by at most the time since the reader's last
 * asking without it: the first half can be that much too long and the second that much too
 * short, which can take it below zero when the page asked in between.
 */
export function timing(seen: Sighting): Timing {
  if (seen.indexed === null || seen.shown === null) {
    throw new Error(`no timing for a write that did not arrive: ${verdict(seen)}`);
  }
  return {
    appendToIndex: seen.indexed - seen.sent,
    indexToView: seen.shown - seen.indexed,
  };
}
