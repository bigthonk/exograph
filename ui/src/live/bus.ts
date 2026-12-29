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

/** What a listener hears with an event: also the access it came under (`liveAccess`). */
export interface LiveHearing extends LiveEventMeta {
  access: number;
}

type Listener = (event: LiveEvent, meta: LiveHearing) => void;

const listeners = new Set<Listener>();
const keepers = new Set<() => void>();
/** Counts the discards. */
let access = 0;

/** Hears each new live event until the returned call. */
export function subscribeLiveEvents(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * For a listener that keeps anything an event said (a name, an actor, a place) past the
 * turn it arrived in. It hears when the earlier events stop being the viewer's to see,
 * and drops all of it in that turn.
 */
export function subscribeLiveDiscard(listener: () => void): () => void {
  keepers.add(listener);
  return () => {
    keepers.delete(listener);
  };
}

/**
 * The number of the access the events come under now. Every discard starts the next one,
 * and every event is heard with the number it came under. A listener that starts anything
 * from an event (a name it keeps or hands on, a timer, a lookup, a selection still to make)
 * keeps that number with it, and compares it with this one where the thing is used: clearing
 * what it holds on the signal does not reach a copy somebody else took, or work on its way.
 */
export function liveAccess(): number {
  return access;
}

/**
 * The one place where what earlier events said goes: the trace calls it whenever access
 * is no longer confirmed (state.ts) and whenever it discards its history (useLiveTrace.ts).
 * Nothing kept comes back afterwards, also when a check confirms the same access.
 */
export function discardLiveEvents() {
  // First, so that whatever a keeper's clearing sets off already sees the old number as past.
  access += 1;
  for (const keeper of [...keepers]) keeper();
}

export function publishLiveEvent(event: LiveEvent, meta: LiveEventMeta = { replayed: false }) {
  const heard = { ...meta, access };
  for (const listener of listeners) listener(event, heard);
}
