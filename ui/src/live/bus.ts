// New live events as the frame's one stream receives them, for the atlas's Live firing
// (design spec 8.6). The trace drawer's stream publishes each call once its stream is
// open (not the history it loaded first), under the drawer's "Show my own calls" rule,
// and each replayed step, from one connection. While the drawer follows the latest
// session, that is every session's calls; once a session is chosen there, only that
// session's. Small and without dependencies, like atlas/firing.ts.

import type { LiveEvent } from './types';

/** How an event reached the bus: `replayed` for a step the drawer's Replay redraws. */
export interface LiveEventMeta {
  replayed: boolean;
}

type Listener = (event: LiveEvent, meta: LiveEventMeta) => void;

const listeners = new Set<Listener>();

/** Hears each new live event until the returned call. */
export function subscribeLiveEvents(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function publishLiveEvent(event: LiveEvent, meta: LiveEventMeta = { replayed: false }) {
  for (const listener of listeners) listener(event, meta);
}
