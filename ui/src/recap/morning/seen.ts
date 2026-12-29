// The last recap a person marked as seen, in this browser only: where the next one starts
// and what it is compared with (`Visit`, ../window). It holds times, vault ids, note paths,
// the ends and names of links, write ids and the viewer's identity. No note text, no title
// and no token.
//
// Each viewer has an entry of their own in `localStorage`. Only markSeen and forgetSeen
// change it, each from its button: reading, watching and leaving do not.

import { useCallback, useSyncExternalStore } from 'react';

import type { Session } from '../../api/generated';
import type { Visit } from '../window';

export const SEEN_KEY = 'exograph.recap';

/** One viewer as one string: the same person through another agent is another viewer. */
export function viewerOf({ mode, caller }: Pick<Session, 'mode' | 'caller'>): string {
  return JSON.stringify([mode, caller.actor, caller.chain]);
}

const keyOf = (viewer: string) => `${SEEN_KEY}:${viewer}`;

// ---- reading what was stored: anything may be there ----

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const isTexts = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === 'string');
const isTime = (value: unknown): value is number => Number.isSafeInteger(value);

function isSeenWrite(value: unknown): value is Visit['seen'][number] {
  if (!Array.isArray(value) || value.length !== 2 || typeof value[0] !== 'string') return false;
  const stamp: unknown = value[1];
  return isRecord(stamp) && typeof stamp['vault'] === 'string' && isTime(stamp['at']);
}

/** The whole visit or nothing: a part of one would make old notes look new. */
export function parseVisit(text: string | null): Visit | null {
  let value: unknown;
  try {
    value = JSON.parse(text ?? 'null');
  } catch {
    return null;
  }
  if (!isRecord(value)) return null;
  const { viewer, vaults, at, notes, links, seen } = value;
  return typeof viewer === 'string' &&
    isTime(at) &&
    isTexts(vaults) &&
    isTexts(notes) &&
    isTexts(links) &&
    Array.isArray(seen) &&
    seen.every(isSeenWrite)
    ? { viewer, vaults, at, notes, links, seen }
    : null;
}

// ---- the store ----

/** What storage refused to keep, for as long as the page. */
const unsaved = new Map<string, Visit>();
/** The last text read of each entry, and what it says: it can be a megabyte. */
const parsed = new Map<string, { text: string | null; visit: Visit | null }>();
const listeners = new Set<() => void>();

function stored(viewer: string): Visit | null {
  let text: string | null = null;
  try {
    text = window.localStorage.getItem(keyOf(viewer));
  } catch {
    // Storage is off.
  }
  const last = parsed.get(viewer);
  if (last && last.text === text) return last.visit;
  const visit = parseVisit(text);
  parsed.set(viewer, { text, visit });
  return visit;
}

/** The last recap `viewer` marked as seen here. */
export function readSeen(viewer: string): Visit | null {
  return onlyHere(viewer) ?? stored(viewer);
}

/** The one storage refused, unless another tab has stored a later one since. */
function onlyHere(viewer: string): Visit | null {
  const here = unsaved.get(viewer);
  const kept = stored(viewer);
  return here && !(kept && kept.at >= here.at) ? here : null;
}

/** Keeps `visit`, unless a later one is kept already, as by another tab. */
export function markSeen(viewer: string, visit: Visit): void {
  const before = readSeen(viewer);
  if (before && before.viewer === visit.viewer && before.at >= visit.at) return;
  try {
    window.localStorage.setItem(keyOf(viewer), JSON.stringify(visit));
    unsaved.delete(viewer);
  } catch {
    unsaved.set(viewer, visit);
  }
  for (const listener of listeners) listener();
}

export function forgetSeen(viewer: string): void {
  unsaved.delete(viewer);
  try {
    window.localStorage.removeItem(keyOf(viewer));
  } catch {
    // Storage is off: it held nothing.
  }
  for (const listener of listeners) listener();
}

/** For tests: drops what only the page holds. */
export function resetSeen(): void {
  unsaved.clear();
  parsed.clear();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key.startsWith(`${SEEN_KEY}:`)) listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

/** Until when `viewer` has seen it, and whether that outlasts the page. */
export function useSeen(viewer: string): { until: number | null; kept: boolean } {
  const until = useSyncExternalStore(
    subscribe,
    useCallback(() => readSeen(viewer)?.at ?? null, [viewer]),
  );
  const kept = useSyncExternalStore(
    subscribe,
    useCallback(() => onlyHere(viewer) === null, [viewer]),
  );
  return { until, kept };
}
