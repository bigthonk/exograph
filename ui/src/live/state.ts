// What the frame's one live stream is doing, for a view that shows its calls beside the
// trace drawer (bus.ts carries the calls themselves, and says none of this): whether it is
// connected, what the drawer narrows it to, and when a replay runs or is cut short. The
// trace hook says each change in the turn it happens, before the calls that follow it.

import { useSyncExternalStore } from 'react';

import { discardLiveEvents } from './bus';
import type { StreamStatus } from './types';

export interface LiveState {
  /** `idle` while no trace is mounted. */
  status: StreamStatus;
  polling: boolean;
  /** A chosen session, null to follow the latest, or false to allow no session. */
  session: string | null | false;
  /** The drawer's "Show my own calls". */
  showOwn: boolean;
  replaying: boolean;
  /** How many replays were stopped before their end. */
  stopped: number;
}

type Listener = (now: LiveState, before: LiveState) => void;

const IDLE: LiveState = {
  status: 'idle',
  polling: false,
  session: null,
  showOwn: false,
  replaying: false,
  stopped: 0,
};
const listeners = new Set<Listener>();
// A filter change clears Atlas trails, presence and outstanding claim lookups.
// An idle status alone leaves the list of observed calls intact.
const WITHHELD: LiveState = { ...IDLE, session: false };
let current = IDLE;
let state = IDLE;

/** Hears each change until the returned call. */
export function subscribeLiveState(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function readLiveState(): LiveState {
  return state;
}

/** Keep stream updates private until the same scope has been confirmed. */
export function withholdLiveState(withhold: boolean) {
  // Names and actors kept from earlier calls go with the marks, whatever the filter was.
  if (withhold) discardLiveEvents();
  const before = state;
  state = withhold ? WITHHELD : current;
  if (state === before) return;
  for (const listener of [...listeners]) listener(state, before);
}

export function publishLiveState(change: Partial<LiveState>) {
  current = { ...current, ...change };
  if (state !== WITHHELD) withholdLiveState(false);
}

/** No trace is mounted any more. */
export function resetLiveState() {
  publishLiveState(IDLE);
}

export function useLiveState(): LiveState {
  return useSyncExternalStore(subscribeLiveState, readLiveState);
}
