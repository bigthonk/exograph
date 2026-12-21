// New live events as the frame's one stream receives them, for the atlas's Live firing
// (design spec 8.6). The trace drawer's stream publishes each event it shows once it is
// open (not the history it loaded first), and each replayed step, so the atlas paints the
// same calls the drawer lists, under the same "Show my own calls" rule, from one
// connection. Small and without dependencies, like atlas/firing.ts.

import type { LiveEvent } from './types';

const listeners = new Set<(event: LiveEvent) => void>();

/** Hears each new live event until the returned call. */
export function subscribeLiveEvents(listener: (event: LiveEvent) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function publishLiveEvent(event: LiveEvent) {
  for (const listener of listeners) listener(event);
}
