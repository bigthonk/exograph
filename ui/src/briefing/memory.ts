// What the briefing remembers between visits, in this browser only: the day of the last
// visit to each project (and where a briefing that could not be read whole started), the
// lines a person pinned, the items they marked as seen, and the item they last opened. The server keeps none of it: its only write is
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

/**
 * The latest day a briefing of a project was read with its changes whole, the visit day
 * before it, and the day that briefing's window started on.
 */
export interface Visit {
  day: string;
  previous: string | null;
  since: string | null;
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
  /**
   * By `scopeKey`: the day the window started on when the changes of a project could not
   * be read whole. Until they are, no later window starts after it.
   */
  unfinished: Record<string, string>;
  /** By vault id. */
  vaults: Record<string, VaultMemory>;
}

/** The most pins and seen marks kept for one vault; the oldest go first. */
export const MAX_PINS = 100;
export const MAX_SEEN = 500;
/** The most projects a visit, or an unfinished window, is kept for; the oldest go first. */
export const MAX_PROJECTS = 200;

/** `record` with `key` set last, and no more than `MAX_PROJECTS` entries. */
function withEntry<T>(record: Record<string, T>, key: string, value: T): Record<string, T> {
  const others = Object.entries(record).filter(([k]) => k !== key);
  return Object.fromEntries([...others, [key, value] as const].slice(-MAX_PROJECTS));
}

export const EMPTY: Memory = { last: null, visits: {}, unfinished: {}, vaults: {} };
const NO_VAULT: VaultMemory = { pins: [], seen: [], opened: null };

/**
 * What a seen mark is kept under. `mark` is the group, and for a change also where the
 * line is in its own life (`change:scheduled`, digest.ts `markOf`): a line seen while it
 * "starts later" is news again once it is in effect.
 */
export function seenKey(mark: string, ref: LineRef): string {
  return JSON.stringify([mark, ref.note, ref.line]);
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
  const dayOr = (text: unknown) => (typeof text === 'string' && isDay(text) ? text : null);
  return { day, previous: dayOr(previous), since: dayOr(value['since']) };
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
  const unfinished: Record<string, string> = {};
  if (isRecord(value['unfinished'])) {
    for (const [key, day] of Object.entries(value['unfinished'])) {
      if (typeof day === 'string' && isDay(day)) unfinished[key] = day;
    }
  }
  const vaults: Record<string, VaultMemory> = {};
  if (isRecord(value['vaults'])) {
    for (const [vault, kept] of Object.entries(value['vaults'])) vaults[vault] = vaultOf(kept);
  }
  return { last: scopeOf(value['last']), visits, unfinished, vaults };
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
    Object.keys(after.unfinished).length === 0 &&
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

/** Marks an item as seen, or takes the mark away. `mark` is as `seenKey` takes it. */
export function toggleSeen(memory: Memory, vault: string, mark: string, ref: LineRef): Memory {
  const key = seenKey(mark, ref);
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

/** Why a window starts where it does. */
export type Basis =
  /** On the day of the last visit (or the day before, with a margin). */
  | 'last-visit'
  /** Nothing is remembered: yesterday. */
  | 'yesterday'
  /** Where an earlier briefing, whose changes could not be read whole, started. */
  | 'unfinished';

export interface VisitWindow {
  since: string;
  basis: Basis;
  /** The day of the visit before this one, when one is remembered. */
  visited: string | null;
  /** The visit to remember once the changes of this briefing were read whole. */
  next: Visit;
}

/**
 * The window a visit opens on. A visit is a day, because a line's write time is a day:
 * on the day of the last visit nothing tells what was written before it from what was
 * written after, so the window starts on that day, included. Opening the briefing again
 * the same day keeps the window it had.
 *
 * `margin` is a number of days to start earlier than the last visit: the stamp is the
 * server's day, and a server whose day is behind this browser's goes on stamping
 * "yesterday" after a visit. `unfinished` is where an earlier briefing that could not be
 * read whole started: the window never starts after it.
 */
export function visitWindow(
  visit: Visit | undefined,
  today: string,
  { unfinished = null, margin = 0 }: { unfinished?: string | null; margin?: number } = {},
): VisitWindow {
  const yesterday = addDays(today, -1);
  const basisOf = (since: string, lastStart: string | null): Basis =>
    lastStart === null
      ? since < yesterday
        ? 'unfinished'
        : 'yesterday'
      : since < lastStart
        ? 'unfinished'
        : 'last-visit';
  if (visit && visit.day >= today) {
    // Today's visit, opened again (or a clock that went back): the window it had.
    const visited = visit.previous !== null && visit.previous < today ? visit.previous : null;
    const lastStart = visited === null ? null : addDays(visited, -margin);
    const since =
      visit.since !== null && visit.since < today ? visit.since : (lastStart ?? yesterday);
    return { since, basis: basisOf(since, lastStart), visited, next: visit };
  }
  const visited = visit?.day ?? null;
  const lastStart = visited === null ? null : addDays(visited, -margin);
  const usual = lastStart ?? yesterday;
  const since = unfinished !== null && unfinished < usual ? unfinished : usual;
  return {
    since,
    basis: basisOf(since, lastStart),
    visited,
    next: { day: today, previous: visited, since },
  };
}

/** Records the visit of a briefing whose changes were read whole; nothing is unfinished then. */
export function rememberVisit(memory: Memory, scope: Scope, next: Visit): Memory {
  const key = scopeKey(scope);
  const before = memory.visits[key];
  const same =
    before !== undefined &&
    before.day === next.day &&
    before.previous === next.previous &&
    before.since === next.since;
  if (same && memory.unfinished[key] === undefined) return memory;
  const unfinished = Object.fromEntries(
    Object.entries(memory.unfinished).filter(([k]) => k !== key),
  );
  return { ...memory, visits: withEntry(memory.visits, key, next), unfinished };
}

/**
 * Records where the window of a briefing started whose changes could not be read whole.
 * An earlier start already remembered stays.
 */
export function rememberUnfinished(memory: Memory, scope: Scope, since: string): Memory {
  const key = scopeKey(scope);
  const before = memory.unfinished[key];
  if (before !== undefined && before <= since) return memory;
  return { ...memory, unfinished: withEntry(memory.unfinished, key, since) };
}
