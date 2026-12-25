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

const refOf = ({ note, line }: LineRef): LineRef => ({ note, line });
const without = <T extends LineRef>(list: T[], ref: LineRef): T[] =>
  list.filter((other) => !sameRef(other, ref));

function withChoices(
  state: RediscoveryState,
  vault: string,
  change: (choices: VaultChoices) => VaultChoices,
): RediscoveryState {
  return { ...state, vaults: { ...state.vaults, [vault]: change(choicesOf(state, vault)) } };
}

/** The line a project has for `day`, if one was offered. */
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

/** The snooze a line has, also one that is over: it is why the line came back. */
export function snoozeOf(
  state: RediscoveryState,
  vault: string,
  ref: LineRef,
): Snoozed | undefined {
  return choicesOf(state, vault).snoozed.find((s) => sameRef(s, ref));
}

/**
 * Takes back a dismissal or a snooze. `before` is the snooze the line had until then
 * (`snoozeOf`), which may be the only reason it was offered.
 */
export function putBack(
  state: RediscoveryState,
  vault: string,
  ref: LineRef,
  before?: Snoozed,
): RediscoveryState {
  return withChoices(state, vault, (c) => ({
    ...c,
    dismissed: without(c.dismissed, ref),
    snoozed: [
      ...without(c.snoozed, ref),
      ...(before ? [{ ...refOf(ref), until: before.until }] : []),
    ],
  }));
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
  const snoozed = snoozeOf(state, vault, ref);
  return snoozed !== undefined && day < snoozed.until;
}

/**
 * The day from which a snoozed line was to come back, when it has not yet: it was not
 * offered in this project since. On the day it comes back it is still due, so that a
 * refresh gives the same answer.
 */
export function dueSince(
  state: RediscoveryState,
  vault: string,
  project: string,
  day: string,
  ref: LineRef,
): string | undefined {
  const snoozed = snoozeOf(state, vault, ref);
  if (!snoozed || day < snoozed.until) return undefined;
  const back = (state.shown[project] ?? []).some(
    (shown) => sameRef(shown, ref) && shown.day >= snoozed.until && shown.day < day,
  );
  return back ? undefined : snoozed.until;
}

/**
 * The notes to read before any other, for `loadProject`'s `first`: that of the line the
 * day already has, which a reading with a budget could otherwise leave out.
 */
export function notesToRead(state: RediscoveryState, scope: Scope, day: string): string[] {
  const shown = shownOn(state, scopeKey(scope), day);
  return shown ? [shown.note] : [];
}

// ---- reading what was stored: anything may be there ----

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const listOf = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const texts = (value: unknown): string[] =>
  listOf(value).filter((text): text is string => typeof text === 'string' && text !== '');

function refIn(value: unknown): LineRef[] {
  if (!isRecord(value)) return [];
  const { note, line } = value;
  return typeof note === 'string' && typeof line === 'string' && note && line
    ? [{ note, line }]
    : [];
}

/** References with a day under `name`; one without a real day is left out. */
function dated(value: unknown, name: 'day' | 'until'): Array<[LineRef, string]> {
  return listOf(value).flatMap((one) => {
    const day = isRecord(one) ? one[name] : undefined;
    if (typeof day !== 'string' || !isDay(day)) return [];
    return refIn(one).map((ref): [LineRef, string] => [ref, day]);
  });
}

/** What one identity's entry holds; anything that is not as written above is left out. */
export function parseState(value: unknown): RediscoveryState {
  if (!isRecord(value)) return START;
  const shown = isRecord(value['shown']) ? Object.entries(value['shown']) : [];
  const vaults = isRecord(value['vaults']) ? Object.entries(value['vaults']) : [];
  return {
    off: value['off'] === true,
    onThisDay: value['onThisDay'] !== false,
    shown: Object.fromEntries(
      shown.map(([key, list]) => [key, dated(list, 'day').map(([ref, day]) => ({ day, ...ref }))]),
    ),
    vaults: Object.fromEntries(
      vaults.flatMap(([vault, kept]) =>
        isRecord(kept)
          ? [
              [
                vault,
                {
                  dismissed: listOf(kept['dismissed']).flatMap(refIn),
                  snoozed: dated(kept['snoozed'], 'until').map(([ref, until]) => ({
                    ...ref,
                    until,
                  })),
                  notes: texts(kept['notes']),
                  folders: texts(kept['folders']),
                },
              ],
            ]
          : [],
      ),
    ),
  };
}

// ---- the store ----

/** What storage holds, as text; undefined when it cannot be read at all. */
function readText(): string | null | undefined {
  try {
    return window.localStorage.getItem(REDISCOVERY_KEY);
  } catch {
    return undefined;
  }
}

/** The entries of all identities in what storage holds. */
function callersIn(text: string | null | undefined): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(text ?? 'null');
    if (isRecord(parsed) && parsed['v'] === 1 && isRecord(parsed['callers'])) {
      return parsed['callers'];
    }
  } catch {
    // It holds something else: start from nothing.
  }
  return {};
}

function writeStored(callers: Record<string, unknown>): boolean {
  try {
    if (Object.keys(callers).length === 0) window.localStorage.removeItem(REDISCOVERY_KEY);
    else window.localStorage.setItem(REDISCOVERY_KEY, JSON.stringify({ v: 1, callers }));
    return true;
  } catch {
    return false;
  }
}

// Storage is what holds, so it is read each time: another tab may have changed it while
// nothing here was listening. The parsed states are kept for as long as the text is the
// same one, and so are the same objects from one render to the next.
let parsed: { text: string | null | undefined; states: Map<string, RediscoveryState> } = {
  text: undefined,
  states: new Map(),
};
/** By identity, what storage refused: it holds for as long as the page. */
const refused = new Map<string, RediscoveryState>();
const listeners = new Set<() => void>();

function current(viewer: string): RediscoveryState {
  const own = refused.get(viewer);
  if (own) return own;
  const text = readText();
  if (text !== parsed.text) parsed = { text, states: new Map() };
  let state = parsed.states.get(viewer);
  if (!state) {
    state = parseState(callersIn(text)[viewer]);
    parsed.states.set(viewer, state);
  }
  return state;
}

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === REDISCOVERY_KEY) listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

type Change = (state: RediscoveryState) => RediscoveryState;

/** Makes `change` to what storage holds at this moment. False when it changes nothing. */
function apply(viewer: string, change: Change): boolean {
  const before = current(viewer);
  const after = change(before);
  if (after === before || JSON.stringify(after) === JSON.stringify(before)) return false;
  const others = Object.entries(callersIn(readText())).filter(([who]) => who !== viewer);
  const mine: Array<[string, unknown]> = after === START ? [] : [[viewer, after]];
  if (writeStored(Object.fromEntries([...others, ...mine]))) refused.delete(viewer);
  else refused.set(viewer, after);
  return true;
}

// Changes made here that another tab may have written over: it can have read storage
// before they were in it, and written after.
let unsettled: Array<[string, Change]> = [];

/** Makes the last changes once more, in their order, while no other tab does the same. */
function settle(): void {
  const changes = unsettled;
  unsettled = [];
  for (const [viewer, change] of changes) apply(viewer, change);
  emit();
}

/**
 * Changes what is remembered for `viewer`: at once, and then again under a lock that the
 * tabs of a browser share, so that two of them changing it in the same moment both keep
 * their change. `change` may run more than once, and must come to the same when it does.
 * A browser gives no lock to a page served over plain http from another machine; there
 * the first time has to do.
 */
export function updateRediscovery(viewer: string, change: Change): void {
  const changed = apply(viewer, change);
  emit();
  const locks = (navigator as { locks?: LockManager }).locks;
  if (!changed || !locks) return;
  unsettled.push([viewer, change]);
  if (unsettled.length > 1) return;
  locks.request(REDISCOVERY_KEY, settle).catch(() => {
    unsettled = [];
  });
}

/** Forgets everything the card remembers for `viewer`, exclusions included. */
export function forgetRediscovery(viewer: string): void {
  updateRediscovery(viewer, () => START);
}

/** For tests: drops what the page holds, so the next read is from storage. */
export function resetRediscovery(): void {
  parsed = { text: undefined, states: new Map() };
  refused.clear();
  unsettled = [];
  emit();
}

export interface RediscoveryHandle {
  state: RediscoveryState;
  /** False when the browser refused to store it: it lasts as long as the page. */
  kept: boolean;
  update: (change: Change) => void;
  forget: () => void;
}

/** What is remembered for the signed-in identity, and the ways to change it. */
export function useRediscoveryState(viewer: string): RediscoveryHandle {
  const state = useSyncExternalStore(subscribe, () => current(viewer));
  const isKept = useSyncExternalStore(subscribe, () => !refused.has(viewer));
  const update = useCallback<RediscoveryHandle['update']>(
    (change) => {
      updateRediscovery(viewer, change);
    },
    [viewer],
  );
  const forget = useCallback(() => {
    forgetRediscovery(viewer);
  }, [viewer]);
  return { state, kept: isKept, update, forget };
}
