// What this browser remembers of the milestones: which were shown, by viewer and scope, and
// the viewer's two choices. One key of `localStorage`, `exograph.milestones`. It holds the
// viewer's identity, the vault and the folder's path, the kinds shown and their level: no
// note text, no note's path, no date and no line id. Nothing of it is sent anywhere.
//
// A milestone is remembered by its kind and level, not by its date or evidence. So one whose
// date moves (a backfill, a source out of reach, a server in another time zone) is not shown
// a second time, and neither is a lower level after a higher one.

import { useCallback, useMemo, useSyncExternalStore } from 'react';

import type { Session } from '../../api/generated';
import { scopeKey } from '../../briefing/scope';
import { KINDS, type Kind, type Milestone, type Scope } from './types';

export const STORAGE_KEY = 'exograph.milestones';

/** The highest level shown of each kind; 0 for a first. */
export type Shown = Partial<Record<Kind, number>>;

export interface Memory {
  /** The viewer asked for no milestone to appear by itself. */
  off: boolean;
  /** The viewer asked for size landmarks. */
  sizes: boolean;
  /** By `scopeKey`. */
  shown: Record<string, Shown>;
}

export const EMPTY: Memory = { off: false, sizes: false, shown: {} };

/** One viewer as one string: the same person through another agent is another viewer. */
export function viewerKey({ mode, caller }: Pick<Session, 'mode' | 'caller'>): string {
  return JSON.stringify([mode, caller.actor, caller.chain]);
}

export function isNew(memory: Memory, scope: Scope, milestone: Milestone): boolean {
  const level = memory.shown[scopeKey(scope)]?.[milestone.kind];
  return level === undefined || milestone.level > level;
}

export function withShown(memory: Memory, scope: Scope, milestone: Milestone): Memory {
  if (!isNew(memory, scope, milestone)) return memory;
  const key = scopeKey(scope);
  const shown = { ...memory.shown[key], [milestone.kind]: milestone.level };
  return { ...memory, shown: { ...memory.shown, [key]: shown } };
}

// ---- reading what was stored: anything may be there ----

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

function memoryOf(value: unknown): Memory {
  if (!isRecord(value)) return EMPTY;
  const scopes = isRecord(value['shown']) ? value['shown'] : {};
  const shown = Object.fromEntries(
    Object.entries(scopes).map(([scope, kinds]) => [
      scope,
      Object.fromEntries(
        KINDS.flatMap((kind) => {
          const level = isRecord(kinds) ? kinds[kind] : undefined;
          return typeof level === 'number' && level >= 0 ? [[kind, level] as const] : [];
        }),
      ) as Shown,
    ]),
  );
  return { off: value['off'] === true, sizes: value['sizes'] === true, shown };
}

function parse(text: string | null): Record<string, unknown> {
  try {
    const stored: unknown = JSON.parse(text ?? 'null');
    if (isRecord(stored) && stored['v'] === 1 && isRecord(stored['viewers'])) {
      return stored['viewers'];
    }
  } catch {
    // Something else is there: start from nothing.
  }
  return {};
}

// ---- the store ----

// What storage refused to keep lasts as long as the page.
let unsaved: string | null = null;
const listeners = new Set<() => void>();

function text(): string | null {
  if (unsaved !== null) return unsaved;
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === STORAGE_KEY) listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

export function readMemory(viewer: string): Memory {
  return memoryOf(parse(text())[viewer]);
}

/** Stores the parts of all viewers; without any, nothing is kept at all. */
function write(viewers: Record<string, unknown>): void {
  const none = Object.keys(viewers).length === 0;
  const next = JSON.stringify({ v: 1, viewers });
  try {
    if (none) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, next);
    unsaved = null;
  } catch {
    unsaved = next;
  }
  for (const listener of listeners) listener();
}

/** Changes one viewer's part of what is stored now, so another tab's choice is not undone. */
export function updateMemory(viewer: string, change: (memory: Memory) => Memory): void {
  const viewers = parse(text());
  const before = memoryOf(viewers[viewer]);
  const after = change(before);
  if (after === before) return;
  write({ ...viewers, [viewer]: after });
}

/** Removes everything kept for a viewer, both choices included. */
export function forgetMilestones(viewer: string): void {
  const { [viewer]: before, ...others } = parse(text());
  if (before === undefined) return;
  write(others);
}

/** For tests: drops what only the page holds. */
export function resetMemory(): void {
  unsaved = null;
}

export function useMilestoneMemory(viewer: string): Memory {
  const stored = useSyncExternalStore(
    subscribe,
    useCallback(() => JSON.stringify(parse(text())[viewer] ?? null), [viewer]),
  );
  return useMemo(() => memoryOf(JSON.parse(stored)), [stored]);
}
