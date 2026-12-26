// New live events as the frame streams or polls for them, for the atlas's Live firing
// (design spec 8.6). The drawer keeps initial history and calls caught up after hiding
// out of the Live panel. It publishes new calls under its "Show my own calls" rule
// and each replayed step. While the drawer follows the latest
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
