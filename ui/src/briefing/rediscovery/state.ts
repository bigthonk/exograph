// What the rediscovery card remembers, in this browser only and per signed-in identity:
// which line it offered on which day, what the person put off, dismissed or excluded, and
// whether they turned the card off. The server keeps none of it.
//
// As in `../memory.ts`, it is references and never content: an identity, vault ids, note
// paths, line ids and days. No words of a line, no title, no source and no reason is
// stored, so whatever is shown for a reference was read again with the access the person
// has now (check.ts).
//
// What the person decided holds for a vault, whether they look at all of it or at one of
// its folders. Which line a day has is kept per project, a vault or a folder of it.

import { useCallback, useSyncExternalStore } from 'react';

import { sameRef, type LineRef } from '../memory';
import { scopeKey, type Scope } from '../scope';
import { isDay } from '../time';
import { daysBetween } from './day';

/** What the names of the card's entries in `localStorage` begin with. */
export const REDISCOVERY_KEY = 'exograph.briefing.rediscovery';

/** Days before a line that was offered may be offered again. */
export const REST_DAYS = 30;
/** Days a snoozed line stays away. */
export const SNOOZE_DAYS = 7;

export interface Shown extends LineRef {
  /** The reader's day it was offered on. */
  day: string;
}

export interface Snoozed extends LineRef {
  /** The first day it may come back. */
  until: string;
}

/** What a person decided about the lines of one vault. */
export interface VaultChoices {
  dismissed: LineRef[];
  snoozed: Snoozed[];
  /** Notes none of whose lines is offered. */
  notes: string[];
  /** Folders none of whose notes is. */
  folders: string[];
}

export interface RediscoveryState {
  /** The person turned the card off. */
  off: boolean;
  /** Whether a memory may be offered because it is from this day of an earlier year. */
  onThisDay: boolean;
  /** By `scopeKey`: what was offered, one line a day, for as long as it has to rest. */
  shown: Record<string, Shown[]>;
  /** By vault id. */
  vaults: Record<string, VaultChoices>;
}

export const START: RediscoveryState = { off: false, onThisDay: true, shown: {}, vaults: {} };
const NO_CHOICES: VaultChoices = { dismissed: [], snoozed: [], notes: [], folders: [] };

export function choicesOf(state: RediscoveryState, vault: string): VaultChoices {
  return state.vaults[vault] ?? NO_CHOICES;
}

// ---- changes, as pure functions: one that changes nothing gives the same object back ----

export const refOf = ({ note, line }: LineRef): LineRef => ({ note, line });
const without = <T extends LineRef>(list: T[], ref: LineRef): T[] =>
  list.filter((other) => !sameRef(other, ref));

function withChoices(
  state: RediscoveryState,
  vault: string,
  change: (choices: VaultChoices) => VaultChoices,
): RediscoveryState {
  return { ...state, vaults: { ...state.vaults, [vault]: change(choicesOf(state, vault)) } };
}

/**
 * The line a project has for `day`, if one was offered. Two tabs that opened in the same
 * moment may each have offered one: both then go by the first in the order of `stateOf`.
 */
export function shownOn(state: RediscoveryState, project: string, day: string): Shown | undefined {
  return state.shown[project]?.find((shown) => shown.day === day);
}

/**
 * Whether a line was offered within `REST_DAYS` of `day`, on another day. Either side of
 * it: after a flight west, or a clock set back, the last days shown are ahead.
 */
export function isResting(
  state: RediscoveryState,
  project: string,
  day: string,
  ref: LineRef,
): boolean {
  return (state.shown[project] ?? []).some(
    (shown) =>
      shown.day !== day &&
      sameRef(shown, ref) &&
      Math.abs(daysBetween(shown.day, day)) <= REST_DAYS,
  );
}

/** The vault of a project's key (`scopeKey`); undefined for a key of another form. */
function vaultOf(project: string): string | undefined {
  try {
    const parsed: unknown = JSON.parse(project);
    const vault: unknown = Array.isArray(parsed) ? parsed[0] : undefined;
    return typeof vault === 'string' ? vault : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Forgets, for every project, the lines that no longer have to rest on `day`. A snooze
 * whose line came back on one of the days forgotten goes with it: without that day, the
 * line would be due once more.
 */
export function forgetOld(state: RediscoveryState, day: string): RediscoveryState {
  const rests = (one: Shown) => Math.abs(daysBetween(one.day, day)) <= REST_DAYS;
  const all = Object.entries(state.shown);
  if (all.every(([, list]) => list.length > 0 && list.every(rests))) return state;
  let next: RediscoveryState = {
    ...state,
    shown: Object.fromEntries(
      all.map(([key, list]) => [key, list.filter(rests)] as const).filter(([, l]) => l.length > 0),
    ),
  };
  for (const [key, list] of all) {
    const vault = vaultOf(key);
    const old = list.filter((one) => !rests(one));
    const cameBack = (s: Snoozed) => old.some((one) => sameRef(one, s) && one.day >= s.until);
    if (vault === undefined || !choicesOf(next, vault).snoozed.some(cameBack)) continue;
    next = withChoices(next, vault, (c) => ({
      ...c,
      snoozed: c.snoozed.filter((s) => !cameBack(s)),
    }));
  }
  return next;
}

/**
 * Records the line offered on `day`. The first one stands: a project has one a day,
 * whichever tab got there first.
 */
export function rememberShown(
  state: RediscoveryState,
  scope: Scope,
  day: string,
  ref: LineRef,
): RediscoveryState {
  const project = scopeKey(scope);
  if (state.off || shownOn(state, project, day)) return state;
  const next = forgetOld(state, day);
  const resting = next.shown[project] ?? [];
  return { ...next, shown: { ...next.shown, [project]: [...resting, { day, ...refOf(ref) }] } };
}

export function dismiss(state: RediscoveryState, vault: string, ref: LineRef): RediscoveryState {
  return withChoices(state, vault, (c) => ({
    ...c,
    dismissed: [...without(c.dismissed, ref), refOf(ref)],
    snoozed: without(c.snoozed, ref),
  }));
}

export function snooze(
  state: RediscoveryState,
  vault: string,
  ref: LineRef,
  until: string,
): RediscoveryState {
  return withChoices(state, vault, (c) => ({
    ...c,
    snoozed: [...without(c.snoozed, ref), { ...refOf(ref), until }],
  }));
}

/** The day a line was snoozed until, also when that is over. */
function untilOf(state: RediscoveryState, vault: string, ref: LineRef): string | undefined {
  return choicesOf(state, vault).snoozed.find((s) => sameRef(s, ref))?.until;
}

/** Leaves a note, or everything below a folder, out from now on, or lets it in again. */
export function setExcluded(
  state: RediscoveryState,
  vault: string,
  what: 'notes' | 'folders',
  path: string,
  excluded: boolean,
): RediscoveryState {
  return withChoices(state, vault, (c) => {
    const others = c[what].filter((other) => other !== path);
    return { ...c, [what]: excluded ? [...others, path] : others };
  });
}

/** The snooze of a line that is still running on `day`. */
export function isSnoozed(state: RediscoveryState, vault: string, day: string, ref: LineRef) {
  const until = untilOf(state, vault, ref);
  return until !== undefined && day < until;
}

/**
 * The day from which a snoozed line was to come back, when it has not yet: it was not
 * offered in this project since. That may have been on a day ahead of today, after a
 * flight west. On the day it comes back it is still due, so that a refresh gives the same
 * answer.
 */
export function dueSince(
  state: RediscoveryState,
  vault: string,
  project: string,
  day: string,
  ref: LineRef,
): string | undefined {
  const until = untilOf(state, vault, ref);
  if (until === undefined || day < until) return undefined;
  const back = (state.shown[project] ?? []).some(
    (shown) => sameRef(shown, ref) && shown.day >= until && shown.day !== day,
  );
  return back ? undefined : until;
}

/**
 * The notes to read before any other, for `loadProject`'s `first`: that of the line the
 * day already has, which a reading with a budget could otherwise leave out.
 */
export function notesToRead(state: RediscoveryState, scope: Scope, day: string): string[] {
  const shown = shownOn(state, scopeKey(scope), day);
  return shown ? [shown.note] : [];
}

// ---- the state as entries of storage ----
//
// Each fact has an entry of its own: one line dismissed, one folder left out, the line of
// one day. A tab writes only the entries it changes, so two tabs that change something in
// the same moment cannot undo each other's choice: nothing holds the two together. After
// its value, an entry has a mark that is new each time it is written. By it, Undo knows
// the choice it belongs to from the same choice made again.

type Entries = ReadonlyMap<string, string>;
const nameOf = (...parts: string[]) => JSON.stringify(parts);

function entriesOf(state: RediscoveryState): Entries {
  const entries = new Map<string, string>();
  if (state.off) entries.set(nameOf('off'), 'yes');
  if (!state.onThisDay) entries.set(nameOf('on this day'), 'no');
  for (const [project, list] of Object.entries(state.shown)) {
    for (const { day, note, line } of list) {
      entries.set(nameOf('shown', project, day, note, line), 'yes');
    }
  }
  for (const [vault, choices] of Object.entries(state.vaults)) {
    for (const { note, line } of choices.dismissed) {
      entries.set(nameOf('dismissed', vault, note, line), 'yes');
    }
    for (const { note, line, until } of choices.snoozed) {
      entries.set(nameOf('snoozed', vault, note, line), until);
    }
    for (const path of choices.notes) entries.set(nameOf('note', vault, path), 'out');
    for (const path of choices.folders) entries.set(nameOf('folder', vault, path), 'out');
  }
  return entries;
}

/** A JSON list of non-empty texts; null for anything else, and anything may be stored. */
function textsIn(text: string): string[] | null {
  try {
    const list: unknown = JSON.parse(text);
    return Array.isArray(list) && list.every((one) => typeof one === 'string' && one !== '')
      ? (list as string[])
      : null;
  } catch {
    return null;
  }
}

/** The state some entries make; one that is not as written above is left out. */
export function stateOf(entries: Entries): RediscoveryState {
  if (entries.size === 0) return START;
  let state = START;
  for (const [name, marked] of [...entries].sort(([a], [b]) => (a < b ? -1 : 1))) {
    const [value = ''] = marked.split(' ');
    const [kind, where = '', a = '', b = '', c = '', ...more] = textsIn(name) ?? [];
    if (more.length > 0 || (c && kind !== 'shown')) continue;
    if (kind === 'off') state = { ...state, off: value === 'yes' };
    else if (kind === 'on this day') state = { ...state, onThisDay: value !== 'no' };
    else if (kind === 'shown' && isDay(a) && c) {
      const list = [...(state.shown[where] ?? []), { day: a, note: b, line: c }];
      state = { ...state, shown: { ...state.shown, [where]: list } };
    } else if (kind === 'dismissed' && b) {
      state = withChoices(state, where, (c) => ({
        ...c,
        dismissed: [...c.dismissed, { note: a, line: b }],
      }));
    } else if (kind === 'snoozed' && b && isDay(value)) {
      state = withChoices(state, where, (c) => ({
        ...c,
        snoozed: [...c.snoozed, { note: a, line: b, until: value }],
      }));
    } else if (kind === 'note' && a) state = setExcluded(state, where, 'notes', a, true);
    else if (kind === 'folder' && a) state = setExcluded(state, where, 'folders', a, true);
  }
  return state;
}

// ---- the store ----

const keyOf = (viewer: string, name: string) =>
  `${REDISCOVERY_KEY}:${JSON.stringify(viewer)}:${name}`;

/** What storage holds for `viewer`, by the entry's name. */
function readStored(viewer: string): Map<string, string> {
  const start = keyOf(viewer, '');
  const entries = new Map<string, string>();
  try {
    const storage = window.localStorage;
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (!key?.startsWith(start)) continue;
      const value = storage.getItem(key);
      if (value !== null) entries.set(key.slice(start.length), value);
    }
  } catch {
    // It cannot be read: what this page holds has to do.
  }
  return entries;
}

/** By identity, the entries storage refused, null for one to remove: kept while the page is. */
const refused = new Map<string, Map<string, string | null>>();

/** What holds now: storage, which another tab may have changed, and what it refused. */
function entriesNow(viewer: string): Map<string, string> {
  const entries = readStored(viewer);
  for (const [name, value] of refused.get(viewer) ?? []) {
    if (value === null) entries.delete(name);
    else entries.set(name, value);
  }
  return entries;
}

function write(viewer: string, name: string, value: string | null): void {
  const waiting = refused.get(viewer) ?? new Map<string, string | null>();
  try {
    if (value === null) window.localStorage.removeItem(keyOf(viewer, name));
    else window.localStorage.setItem(keyOf(viewer, name), value);
    waiting.delete(name);
  } catch {
    waiting.set(name, value);
  }
  if (waiting.size === 0) refused.delete(viewer);
  else refused.set(viewer, waiting);
}

// The states last read, so that the same entries are the same object at each render.
const read = new Map<string, { text: string; state: RediscoveryState }>();
const listeners = new Set<() => void>();

function current(viewer: string): RediscoveryState {
  const entries = entriesNow(viewer);
  const text = JSON.stringify([...entries].sort(([a], [b]) => (a < b ? -1 : 1)));
  const before = read.get(viewer);
  if (before?.text === text) return before.state;
  const state = stateOf(entries);
  read.set(viewer, { text, state });
  return state;
}

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key.startsWith(REDISCOVERY_KEY)) listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

export type Change = (state: RediscoveryState) => RediscoveryState;

/** The entries a change wrote, as they were left; null for one that was removed. */
export type Written = ReadonlyMap<string, string | null>;

/** For `takeBack`: the same entries as they were right before; null for one not there. */
const replaced = new WeakMap<Written, Written>();

/** Changes what is remembered for `viewer`: only the entries that differ are written. */
export function updateRediscovery(viewer: string, change: Change): Written {
  const written = new Map<string, string | null>();
  const before = current(viewer);
  const after = change(before);
  if (after === before) return written;
  const were = entriesOf(before);
  const are = entriesOf(after);
  // Forgetting takes everything along, also what this page could not read.
  const old = after === START ? entriesNow(viewer) : were;
  for (const name of old.keys()) if (!are.has(name)) written.set(name, null);
  for (const [name, value] of are) {
    if (were.get(name) === value) continue;
    written.set(name, `${value} ${Math.random().toString(36).slice(2, 10)}`);
  }
  // As storage has them now, with what another tab wrote since this page last looked.
  const now = entriesNow(viewer);
  replaced.set(written, new Map([...written.keys()].map((name) => [name, now.get(name) ?? null])));
  for (const [name, value] of written) write(viewer, name, value);
  emit();
  return written;
}

/** Whether everything a change wrote is still as it left it, here and in other tabs. */
export function stands(viewer: string, written: Written): boolean {
  const now = entriesNow(viewer);
  return (
    written.size > 0 && [...written].every(([name, value]) => (now.get(name) ?? null) === value)
  );
}

/**
 * Takes a change back, and only that: the entries it wrote are again what they were, and
 * no other is touched, whatever another tab decided about the same line. False, and
 * nothing is done, when one of them was changed since.
 */
export function takeBack(viewer: string, written: Written): boolean {
  const were = replaced.get(written);
  if (!were || !stands(viewer, written)) return false;
  for (const [name, value] of were) write(viewer, name, value);
  emit();
  return true;
}

/** Forgets everything the card remembers for `viewer`, exclusions included. */
export function forgetRediscovery(viewer: string): void {
  updateRediscovery(viewer, () => START);
}

/** For tests: drops what the page holds, so the next read is from storage. */
export function resetRediscovery(): void {
  read.clear();
  refused.clear();
  emit();
}

export interface RediscoveryHandle {
  state: RediscoveryState;
  /** False when the browser refused to store it: it lasts as long as the page. */
  kept: boolean;
  update: (change: Change) => Written;
  forget: () => void;
}

/** What is remembered for the signed-in identity, and the ways to change it. */
export function useRediscoveryState(viewer: string): RediscoveryHandle {
  const state = useSyncExternalStore(subscribe, () => current(viewer));
  const isKept = useSyncExternalStore(subscribe, () => !refused.has(viewer));
  const update = useCallback<RediscoveryHandle['update']>(
    (change) => updateRediscovery(viewer, change),
    [viewer],
  );
  const forget = useCallback(() => {
    forgetRediscovery(viewer);
  }, [viewer]);
  return { state, kept: isKept, update, forget };
}
