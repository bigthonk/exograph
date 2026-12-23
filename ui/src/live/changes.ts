// A memory that changed under an open page. An assistant in another window writes
// while the page is open, and a view that read before the write would go on showing
// what it read: an empty welcome page after the first note, "Current" on a line just
// replaced. The frame's live stream reports each write it delivers; coming back to the
// window, and a stream that missed events, are reasons to look again without one. Each
// view then reads again, keeping what it shows until the answer arrives.
//
// A write does not reach the index at once (design spec 8.4): the process holding the
// indexer lease looks at the vaults' files every few seconds. So a write is followed
// by several readings, the last after the 15 seconds the page waits for its own
// writes. Readings are at least a second apart (spec 12), and none is made while the
// page is hidden: it reads once when it shows again.
//
// Plain TypeScript without dependencies, like bus.ts.

/** Why the views read again. */
export type MemoryChange =
  /** A write the live stream delivered: the index takes a while to show it. */
  | 'write'
  /** Something may have been written unseen: the window was away, or events were missed. */
  | 'look';

/**
 * How long a write may take to show in the index: the last reading after it. A write
 * this recent may be missing from what a view has just read.
 */
export const WRITE_SETTLE_MS = 15_000;
/** How long after a write each reading follows it. */
export const WRITE_READINGS_MS = [250, 2000, 6000, WRITE_SETTLE_MS] as const;
/** How long after a reason to look again the one reading follows. */
export const LOOK_READING_MS = 250;
/** The least time between two readings (spec 12: never faster than once a second). */
export const READING_GAP_MS = 1000;

type Listener = () => void;

const listeners = new Set<Listener>();
/** When readings are due (`Date.now()`), soonest first. */
let due: number[] = [];
let lastReading = -Infinity;
/** No reading before this: the server asked for time (`restMemoryReadings`). */
let rested = -Infinity;
let timer: number | undefined;
function hidden(): boolean {
  return document.visibilityState === 'hidden';
}

function arm() {
  if (timer !== undefined) {
    window.clearTimeout(timer);
    timer = undefined;
  }
  const next = due[0];
  if (next === undefined || listeners.size === 0) return;
  const at = Math.max(next, lastReading + READING_GAP_MS, rested);
  timer = window.setTimeout(read, Math.max(at - Date.now(), 0));
}

function read() {
  timer = undefined;
  const now = Date.now();
  // One reading answers every time that is due by now.
  due = due.filter((at) => at > now);
  // A hidden page reads nothing: showing it again is a reason to look (onVisibility).
  if (!hidden()) {
    lastReading = now;
    for (const listener of [...listeners]) listener();
  }
  arm();
}

/** Says the memory changed, or may have: the views read again soon. */
export function publishMemoryChange(change: MemoryChange) {
  if (listeners.size === 0) return;
  const now = Date.now();
  // A reading already due soon is not put off: writes that keep landing would
  // otherwise keep the first reading away.
  const soon = due.find((at) => at <= now + LOOK_READING_MS);
  if (change === 'write') {
    // A later write's readings cover an earlier one's: each reads the whole view.
    const [first, ...rest] = WRITE_READINGS_MS;
    due = [soon ?? now + first, ...rest.map((after) => now + after)];
  } else if (soon === undefined) {
    due = [now + LOOK_READING_MS, ...due];
  }
  arm();
}

/** The longest rest taken from one answer. */
const LONGEST_REST_MS = 3_600_000;

/**
 * A reading's failure, which the page does not show. If the server asked for time with
 * it (`Retry-After`, in seconds), no view reads again before then: nothing on screen
 * holds the wait, as a failure that is shown does.
 */
export function quietFailure(error: unknown) {
  const wait =
    typeof error === 'object' && error !== null && 'retryAfter' in error ? error.retryAfter : 0;
  if (typeof wait !== 'number' || !(wait > 0)) return;
  rested = Math.max(rested, Date.now() + Math.min(wait * 1000, LONGEST_REST_MS));
  arm();
}

function onFocus() {
  publishMemoryChange('look');
}

function onVisibility() {
  if (!hidden()) publishMemoryChange('look');
}

/**
 * Calls `listener` each time the views should read again, until the returned call.
 * While anything listens, the window coming back (focus, or the tab shown again) is a
 * reason to look: it covers writes the stream does not deliver, such as another
 * person's into a shared vault.
 */
export function subscribeMemoryReadings(listener: Listener): () => void {
  if (listeners.size === 0) {
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size > 0) return;
    window.removeEventListener('focus', onFocus);
    document.removeEventListener('visibilitychange', onVisibility);
    // Nothing is left to read again: readings still due are dropped.
    due = [];
    rested = -Infinity;
    arm();
  };
}
