// What the briefing remembers between visits, in this browser only: the day of the last
// visit to each project, the lines a person pinned, the items they marked as seen, and
// the item they last opened. The server keeps none of it: its only write is
// `note_append`, and none of this belongs in a note.
//
// It is kept as references, never as content: an identity, vault ids, note paths, line
// ids and days. No note text, no title and no token is stored, so what is shown for a
// reference is always read again with the caller's access as it is now. It is kept per
// identity (`person:alice`), so one person's pins are not shown to another who signs in
// from the same browser, and it is one key of `localStorage`, `exograph.briefing`, which
// Forget removes. With storage off, it lasts as long as the page.
//
// Losing it loses nothing of the memory: the window falls back to yesterday.

import { useCallback, useSyncExternalStore } from 'react';

import { scopeKey, type Scope } from './scope';
import { addDays, isDay } from './time';

export const STORAGE_KEY = 'exograph.briefing';

/** The groups of the briefing, in the order the page lists them. */
export const GROUPS = ['change', 'inference', 'question', 'stale'] as const;
export type Group = (typeof GROUPS)[number];

/** One line of a note of the vault it is kept under. */
export interface LineRef {
  note: string;
  line: string;
}

/** The latest day the briefing of a project was opened, and the visit day before it. */
export interface Visit {
  day: string;
  previous: string | null;
}

export interface VaultMemory {
  pins: LineRef[];
  /** Items marked as seen, oldest first, as `seenKey` writes them. */
  seen: string[];
  /** The item last opened from the briefing: where the person left off. */
  opened: (LineRef & { group: Group }) | null;
}

export interface Memory {
  /** The project shown last. */
  last: Scope | null;
  /** By `scopeKey`. */
  visits: Record<string, Visit>;
  /** By vault id. */
  vaults: Record<string, VaultMemory>;
}

/** The most pins and seen marks kept for one vault; the oldest go first. */
export const MAX_PINS = 100;
export const MAX_SEEN = 500;

export const EMPTY: Memory = { last: null, visits: {}, vaults: {} };
const NO_VAULT: VaultMemory = { pins: [], seen: [], opened: null };

export function seenKey(group: Group, ref: LineRef): string {
  return JSON.stringify([group, ref.note, ref.line]);
}

export function sameRef(a: LineRef, b: LineRef): boolean {
  return a.note === b.note && a.line === b.line;
}

export function vaultMemory(memory: Memory, vault: string): VaultMemory {
  return memory.vaults[vault] ?? NO_VAULT;
}

// ---- reading what was stored: anything may be there ----

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

function lineRef(value: unknown): LineRef | undefined {
  if (!isRecord(value)) return undefined;
  const { note, line } = value;
  return typeof note === 'string' && typeof line === 'string' && note !== '' && line !== ''
    ? { note, line }
    : undefined;
}

function scopeOf(value: unknown): Scope | null {
  if (!isRecord(value) || typeof value['vault'] !== 'string' || value['vault'] === '') return null;
  const folder = value['folder'];
  return { vault: value['vault'], folder: typeof folder === 'string' && folder ? folder : null };
}

function visitOf(value: unknown): Visit | undefined {
  if (!isRecord(value)) return undefined;
  const { day, previous } = value;
  if (typeof day !== 'string' || !isDay(day)) return undefined;
  return { day, previous: typeof previous === 'string' && isDay(previous) ? previous : null };
}

function vaultOf(value: unknown): VaultMemory {
  if (!isRecord(value)) return NO_VAULT;
  const pins = Array.isArray(value['pins']) ? value['pins'].flatMap((p) => lineRef(p) ?? []) : [];
  const seen = Array.isArray(value['seen'])
    ? value['seen'].filter((s): s is string => typeof s === 'string')
    : [];
  const opened = lineRef(value['opened']);
  const group = isRecord(value['opened']) ? value['opened']['group'] : undefined;
  return {
    pins: pins.slice(-MAX_PINS),
    seen: seen.slice(-MAX_SEEN),
    opened: opened && GROUPS.includes(group as Group) ? { ...opened, group: group as Group } : null,
  };
}

/** What one identity's entry holds; anything that is not as written above is left out. */
export function parseMemory(value: unknown): Memory {
  if (!isRecord(value)) return EMPTY;
  const visits: Record<string, Visit> = {};
  if (isRecord(value['visits'])) {
    for (const [key, visit] of Object.entries(value['visits'])) {
      const parsed = visitOf(visit);
      if (parsed) visits[key] = parsed;
    }
  }
  const vaults: Record<string, VaultMemory> = {};
  if (isRecord(value['vaults'])) {
    for (const [vault, kept] of Object.entries(value['vaults'])) vaults[vault] = vaultOf(kept);
  }
  return { last: scopeOf(value['last']), visits, vaults };
}

// ---- the store ----

interface Stored {
  v: 1;
  /** By identity, such as `person:alice`. */
  callers: Record<string, unknown>;
}

function readStored(): Stored {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null');
    if (isRecord(parsed) && parsed['v'] === 1 && isRecord(parsed['callers'])) {
      return { v: 1, callers: parsed['callers'] };
    }
  } catch {
    // Storage is off, or holds something else: start from nothing.
  }
  return { v: 1, callers: {} };
}

/** Whether what is remembered outlasts the page. */
function writeStored(stored: Stored): boolean {
  try {
    if (Object.keys(stored.callers).length === 0) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
    return true;
  } catch {
    return false;
  }
}

// What each identity's memory is now. The page reads it from here, so a choice still
// holds for as long as the page when storage refuses it.
const held = new Map<string, Memory>();
let kept = true;
const listeners = new Set<() => void>();

function current(actor: string): Memory {
  let memory = held.get(actor);
  if (!memory) {
    memory = parseMemory(readStored().callers[actor]);
    held.set(actor, memory);
  }
  return memory;
}

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  // Another tab changed it: read it again.
  const onStorage = (event: StorageEvent) => {
    if (event.key !== null && event.key !== STORAGE_KEY) return;
    held.clear();
    listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

/** Changes what is remembered for `actor`; a change that changes nothing is not written. */
export function updateMemory(actor: string, change: (memory: Memory) => Memory): void {
  const before = current(actor);
  const after = change(before);
  if (after === before) return;
  held.set(actor, after);
  const stored = readStored();
  const empty =
    after.last === null &&
    Object.keys(after.visits).length === 0 &&
    Object.keys(after.vaults).length === 0;
  if (empty)
    stored.callers = Object.fromEntries(
      Object.entries(stored.callers).filter(([a]) => a !== actor),
    );
  else stored.callers[actor] = after;
  kept = writeStored(stored);
  emit();
}

/** Forgets everything remembered for `actor`. */
export function forgetMemory(actor: string): void {
  updateMemory(actor, (memory) => (memory === EMPTY ? memory : EMPTY));
}

/** For tests: drops what the page holds, so the next read is from storage. */
export function resetMemory(): void {
  held.clear();
  kept = true;
  emit();
}

export interface MemoryHandle {
  memory: Memory;
  /** False when the browser refused to store it: it lasts as long as the page. */
  kept: boolean;
  update: (change: (memory: Memory) => Memory) => void;
  forget: () => void;
}

/** What is remembered for the signed-in identity, and the ways to change it. */
export function useMemory(actor: string): MemoryHandle {
  const memory = useSyncExternalStore(subscribe, () => current(actor));
  const isKept = useSyncExternalStore(subscribe, () => kept);
  const update = useCallback(
    (change: (memory: Memory) => Memory) => {
      updateMemory(actor, change);
    },
    [actor],
  );
  const forget = useCallback(() => {
    forgetMemory(actor);
  }, [actor]);
  return { memory, kept: isKept, update, forget };
}

// ---- changes, as pure functions ----

function withVault(memory: Memory, vault: string, change: (v: VaultMemory) => VaultMemory): Memory {
  const before = vaultMemory(memory, vault);
  const after = change(before);
  return after === before ? memory : { ...memory, vaults: { ...memory.vaults, [vault]: after } };
}

/** Pins a line, or takes its pin away. */
export function togglePin(memory: Memory, vault: string, ref: LineRef): Memory {
  return withVault(memory, vault, (v) => ({
    ...v,
    pins: v.pins.some((p) => sameRef(p, ref))
      ? v.pins.filter((p) => !sameRef(p, ref))
      : [...v.pins, { note: ref.note, line: ref.line }].slice(-MAX_PINS),
  }));
}

/** Marks an item as seen, or takes the mark away. */
export function toggleSeen(memory: Memory, vault: string, group: Group, ref: LineRef): Memory {
  const key = seenKey(group, ref);
  return withVault(memory, vault, (v) => ({
    ...v,
    seen: v.seen.includes(key)
      ? v.seen.filter((s) => s !== key)
      : [...v.seen, key].slice(-MAX_SEEN),
  }));
}

/** Remembers the item a person opened, so the next visit can lead back to it. */
export function rememberOpened(memory: Memory, vault: string, group: Group, ref: LineRef): Memory {
  return withVault(memory, vault, (v) =>
    v.opened && v.opened.group === group && sameRef(v.opened, ref)
      ? v
      : { ...v, opened: { note: ref.note, line: ref.line, group } },
  );
}

export function rememberScope(memory: Memory, scope: Scope): Memory {
  const { last } = memory;
  return last && last.vault === scope.vault && last.folder === scope.folder
    ? memory
    : { ...memory, last: { vault: scope.vault, folder: scope.folder } };
}

/**
 * The window a visit opens on, and the visit to remember once the briefing was read
 * whole. A visit is a day, because a line's write time is a day: on the day of the last
 * visit nothing tells what was written before it from what was written after, so the
 * window starts on that day, included. Opening it again the same day keeps the window.
 */
export function visitWindow(
  visit: Visit | undefined,
  today: string,
): { since: string; basis: 'last-visit' | 'yesterday'; next: Visit } {
  const yesterday = addDays(today, -1);
  if (!visit) return { since: yesterday, basis: 'yesterday', next: { day: today, previous: null } };
  if (visit.day < today) {
    return { since: visit.day, basis: 'last-visit', next: { day: today, previous: visit.day } };
  }
  // Today's visit, opened again (or a clock that went back): the window it had.
  return visit.previous !== null && visit.previous < today
    ? { since: visit.previous, basis: 'last-visit', next: visit }
    : { since: yesterday, basis: 'yesterday', next: visit };
}

/** Records the visit a complete briefing was read on. */
export function rememberVisit(memory: Memory, scope: Scope, next: Visit): Memory {
  const key = scopeKey(scope);
  const before = memory.visits[key];
  if (before && before.day === next.day && before.previous === next.previous) return memory;
  return { ...memory, visits: { ...memory.visits, [key]: next } };
}
