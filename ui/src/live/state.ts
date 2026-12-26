// What the frame's one live stream is doing, for a view that shows its calls beside the
// trace drawer (bus.ts carries the calls themselves, and says none of this): whether it is
// connected, what the drawer narrows it to, and when a replay runs or is cut short. The
// trace hook says each change in the turn it happens, before the calls that follow it.

import { useSyncExternalStore } from 'react';

import type { StreamStatus } from './types';

export interface LiveState {
  /** `idle` while no trace is mounted. */
  status: StreamStatus;
  polling: boolean;
  /** The session chosen in the drawer; null while it follows the latest. */
  session: string | null;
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

export function publishLiveState(change: Partial<LiveState>) {
  const before = state;
  state = { ...before, ...change };
  for (const listener of [...listeners]) listener(state, before);
}

/** No trace is mounted any more. */
export function resetLiveState() {
  publishLiveState(IDLE);
}

export function useLiveState(): LiveState {
  return useSyncExternalStore(subscribeLiveState, readLiveState);
}
