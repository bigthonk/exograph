// Personal browser-only progress for checking dependents of a correction.
// Stored in `localStorage` as one key per `(caller, correction, dependent)`
// under `exograph.review.impact.1.`, so concurrent writes across callers,
// corrections or dependents never overwrite each other. Keyed by caller,
// project (vault), correction and dependent revision (SHA-256 checksum).
// No note text, line text, titles or tokens are stored, and nothing is written
// to the server.

import { useCallback, useMemo, useState, useSyncExternalStore } from 'react';

import type { Session } from '../api/generated';
import {
  isValidLineId,
  isValidLineSpan,
  isValidNotePath,
  isValidRevision,
  type Dependent,
} from './impact';

export const STORAGE_PREFIX = 'exograph.review.impact.1.';
export const MAX_CALLERS = 20;
export const MAX_CORRECTIONS = 100;
export const MAX_DEPENDENTS = 250;
/** Total UTF-8 byte budget across all keys and values stored under `STORAGE_PREFIX`. */
export const MAX_STORAGE_BYTES = 256 * 1024;

export interface CorrectionScope {
  /** Project scope: the vault holding the corrected note. */
  project: string;
  /** Vault-relative path of the corrected note. */
  note: string;
  /** Original line id that was corrected. */
  line: string;
  /** Replacement line id that supersedes `line`. */
  correction: string;
}

/** Map from dependent key (`Dependent['key']`) to inspected dependent revision (checksum). */
export type InspectedMap = Readonly<Record<string, string>>;

export type DependentStatus = 'pending' | 'inspected' | 'reopened';

export interface ProgressSummary {
  total: number;
  inspected: number;
  reopened: number;
  remaining: number;
  savedTotal: number;
  savedOutsideLoaded: number;
}

interface StoredRecord {
  v: 1;
  t: number;
  r: string;
}

/**
 * A removal that failed and waits for a retry. It is for one saved record, and
 * for no record saved later at the same revision. `saved` is that record's
 * exact stored value, set the first time this page can read the key: when the
 * removal is asked, or at its first sight of storage after that. Until then
 * the removal is for what was stored when it was asked, so it lapses as soon
 * as another page writes the key.
 */
interface Removal extends StoredRecord {
  saved?: string;
}

const encoder = new TextEncoder();

function utf8Bytes(text: string): number {
  return encoder.encode(text).byteLength;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const own = <T>(record: Readonly<Record<string, T>>, key: string): T | undefined =>
  Object.hasOwn(record, key) ? record[key] : undefined;

/** Distinct key for the signed-in caller (mode, actor, delegation chain, trust). */
export function callerKey({ mode, caller }: Pick<Session, 'mode' | 'caller'>): string {
  return JSON.stringify([mode, caller.actor, caller.chain, caller.identity_trust]);
}

/** Distinct key for a correction within a project (vault). */
export function correctionKey({ project, note, line, correction }: CorrectionScope): string {
  return JSON.stringify([project, note, line, correction]);
}

/** Storage key for one `(caller, correction, dependentKey)` record. */
export function dependentStorageKey(
  caller: string,
  correction: string,
  dependentKey: string,
): string {
  return `${STORAGE_PREFIX}${caller}\n${correction}\n${dependentKey}`;
}

function parseStorageKey(
  key: string,
): { caller: string; correction: string; dependentKey: string } | null {
  if (!key.startsWith(STORAGE_PREFIX)) return null;
  const parts = key.slice(STORAGE_PREFIX.length).split('\n');
  if (parts.length !== 3) return null;
  const [caller, correction, dependentKey] = parts;
  if (!caller || !correction || !dependentKey || !isValidDependentKey(dependentKey)) return null;
  return { caller, correction, dependentKey };
}

/** Validates that a dependent key holds only `[notePath, lineId | lineSpan | null]`. */
export function isValidDependentKey(key: unknown): key is string {
  if (typeof key !== 'string' || !key) return false;
  try {
    const parsed: unknown = JSON.parse(key);
    if (!Array.isArray(parsed) || parsed.length !== 2) return false;
    const [note, target] = parsed as [unknown, unknown];
    if (!isValidNotePath(note)) return false;
    if (target === null) return true;
    if (typeof target === 'string') return isValidLineId(target);
    return isValidLineSpan(target);
  } catch {
    return false;
  }
}

/** Status of a visible dependent against the caller's saved inspected revisions. */
export function dependentStatus(
  inspected: InspectedMap,
  dependentKey: string,
  revision: string,
): DependentStatus {
  if (!isValidDependentKey(dependentKey) || !isValidRevision(revision)) return 'pending';
  const saved = own(inspected, dependentKey);
  if (saved === undefined) return 'pending';
  return saved === revision ? 'inspected' : 'reopened';
}

/** Counts inspected, reopened and remaining visible dependents, plus saved checks not in `rows`. */
export function summarizeProgress(
  rows: readonly Pick<Dependent, 'key' | 'revision'>[],
  inspected: InspectedMap,
): ProgressSummary {
  let inspectedCount = 0;
  let reopenedCount = 0;
  const loadedKeys = new Set<string>();
  for (const row of rows) {
    loadedKeys.add(row.key);
    const status = dependentStatus(inspected, row.key, row.revision);
    if (status === 'inspected') inspectedCount += 1;
    else if (status === 'reopened') reopenedCount += 1;
  }
  const savedKeys = Object.keys(inspected);
  const savedOutsideLoaded = savedKeys.filter((key) => !loadedKeys.has(key)).length;
  return {
    total: rows.length,
    inspected: inspectedCount,
    reopened: reopenedCount,
    remaining: rows.length - inspectedCount,
    savedTotal: savedKeys.length,
    savedOutsideLoaded,
  };
}

// ---- storage ----

let lastTime = 0;
function nextTimestamp(): number {
  lastTime = Math.max(Date.now(), lastTime + 1);
  return lastTime;
}

function parseRecord(raw: string | null): StoredRecord | null {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed['v'] !== 1) return null;
    const r = parsed['r'];
    if (!isValidRevision(r)) return null;
    const t = typeof parsed['t'] === 'number' && Number.isFinite(parsed['t']) ? parsed['t'] : 0;
    return { v: 1, t, r };
  } catch {
    return null;
  }
}

// A failed mark is local to this page. Keep failed removals separately so a
// new mark cannot displace a pending clear, even at the dependent limit.
const marks = new Map<string, StoredRecord>();
const removals = new Map<string, Removal>();
// Failed removals of checks known only as temporary marks. While reads fail,
// the same revision may also be saved, so these are retried too. They have a
// list of their own so that they cannot displace a retry for a saved check.
const overlaps = new Map<string, Removal>();
const pendingRemovals = [removals, overlaps] as const;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

// Another page wrote `key`, or emptied storage (`null`). What is stored there
// now was saved after every removal waiting here, also at the same revision,
// so those removals lapse and the mark stays. This runs whether or not a view
// is open, and before any view reads storage again.
window.addEventListener('storage', (event: StorageEvent) => {
  const { key } = event;
  if (key !== null && !key.startsWith(STORAGE_PREFIX)) return;
  for (const pending of pendingRemovals) {
    if (key === null) pending.clear();
    else pending.delete(key);
  }
  emit();
});

interface Entry {
  key: string;
  t: number;
  bytes: number;
}

// Give the just-written key first choice even after a clock rollback. Then
// admit the newest records that fit. Each store has the same independent caps.
function prune(entries: Entry[], latest: string, drop: (key: string) => void) {
  const callers = new Map<string, Map<string, number>>();
  let bytes = 0;
  entries.sort((a, b) => Number(b.key === latest) - Number(a.key === latest) || b.t - a.t);
  for (const entry of entries) {
    const parsed = parseStorageKey(entry.key);
    if (!parsed || bytes + entry.bytes > MAX_STORAGE_BYTES) {
      drop(entry.key);
      continue;
    }
    const { caller, correction } = parsed;
    const corrections = callers.get(caller) ?? new Map<string, number>();
    const count = corrections.get(correction) ?? 0;
    if (
      (!callers.has(caller) && callers.size >= MAX_CALLERS) ||
      (count === 0 && corrections.size >= MAX_CORRECTIONS) ||
      count >= MAX_DEPENDENTS
    ) {
      drop(entry.key);
      continue;
    }
    bytes += entry.bytes;
    corrections.set(correction, count + 1);
    callers.set(caller, corrections);
  }
}

function remember(store: Map<string, StoredRecord>, key: string, record: StoredRecord) {
  store.set(key, record);
  const entries = Array.from(store, ([key, value]) => ({
    key,
    t: value.t,
    bytes: utf8Bytes(key) + utf8Bytes(JSON.stringify(value)),
  }));
  prune(entries, key, (victim) => store.delete(victim));
}

function saveMark(key: string, record: StoredRecord) {
  const storage = window.localStorage;
  const entries: Entry[] = [];
  const corrupt: string[] = [];
  for (let i = 0; i < storage.length; i++) {
    const other = storage.key(i);
    if (!other?.startsWith(STORAGE_PREFIX) || other === key) continue;
    const raw = storage.getItem(other);
    const value = parseRecord(raw);
    if (value && raw)
      entries.push({ key: other, t: value.t, bytes: utf8Bytes(other) + utf8Bytes(raw) });
    else if (raw !== null) corrupt.push(other);
  }
  // Recover space taken by unreadable records, without deleting a repaired record.
  for (const victim of corrupt) {
    if (!parseRecord(storage.getItem(victim))) storage.removeItem(victim);
  }
  const raw = JSON.stringify(record);
  entries.push({ key, t: record.t, bytes: utf8Bytes(key) + utf8Bytes(raw) });
  // Do not evict older checks if the browser refuses the new one.
  storage.setItem(key, raw);
  try {
    prune(entries, key, (victim) => storage.removeItem(victim));
    return true;
  } catch {
    // The new check is already persistent even if the browser blocks eviction.
    return false;
  }
}

function readProgress(caller: string, correction: string) {
  const prefix = dependentStorageKey(caller, correction, '');
  const items = new Map<string, string>();
  const stored = new Map<string, string>();
  let kept = true;
  let complete = false;
  try {
    const storage = window.localStorage;
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (!key?.startsWith(prefix)) continue;
      const depKey = key.slice(prefix.length);
      const raw = storage.getItem(key);
      const record = parseRecord(raw);
      if (record && raw !== null && isValidDependentKey(depKey)) {
        items.set(depKey, record.r);
        stored.set(depKey, raw);
      } else kept = false;
    }
    complete = true;
  } catch {
    kept = false;
  }
  for (const pending of pendingRemovals) {
    for (const [key, removal] of pending) {
      if (!key.startsWith(prefix)) continue;
      const depKey = key.slice(prefix.length);
      const raw = stored.get(depKey);
      const sameRevision = raw !== undefined && items.get(depKey) === removal.r;
      if (removal.saved === undefined && complete) {
        // The first sight of storage since the removal was asked: it is for the
        // value found now. With no check of its revision there, it is for none.
        if (!sameRevision) {
          pending.delete(key);
          continue;
        }
        removal.saved = raw;
      }
      // Hide the one saved record only. Until it is known, the revision decides.
      if (removal.saved === undefined ? sameRevision : raw === removal.saved) items.delete(depKey);
      kept = false;
    }
  }
  for (const [key, record] of marks) {
    if (!key.startsWith(prefix)) continue;
    items.set(key.slice(prefix.length), record.r);
    kept = false;
  }
  return { inspected: Object.fromEntries(items), kept };
}

export function readInspected(caller: string, correction: string): InspectedMap {
  return readProgress(caller, correction).inspected;
}

// Remove the one saved record the removal is for: the value it is tied to, or,
// if this is the first sight of storage since it was asked, the check of its
// revision. A record saved again later differs from that value, and stays. A
// failure is kept in `pending` for a retry, or in `removals` once the check is
// known to be saved.
function removeMatching(key: string, removal: Removal, pending = removals) {
  let retry = pending;
  try {
    const storage = window.localStorage;
    const raw = storage.getItem(key);
    if (
      raw !== null &&
      (removal.saved === undefined ? parseRecord(raw)?.r === removal.r : raw === removal.saved)
    ) {
      removal.saved = raw;
      retry = removals;
      storage.removeItem(key);
    }
    for (const list of pendingRemovals) list.delete(key);
  } catch {
    // A retry that fails again is already listed.
    if (retry.get(key) !== removal) remember(retry, key, removal);
  }
}

// A temporary check may also be saved at the same revision: while reads fail
// nobody can tell, so its removal is retried as well, in its own bounded list.
function forgetMark(key: string, expected: Removal) {
  const temporary = marks.delete(key);
  removeMatching(key, expected, temporary ? overlaps : removals);
}

// Retry only removals for this caller and correction. A newer inspection,
// at another revision or at the same one, must survive recovery in a stale tab.
function retryRemovals(caller: string, correction: string) {
  const prefix = dependentStorageKey(caller, correction, '');
  for (const pending of pendingRemovals) {
    for (const [key, record] of pending) {
      if (key.startsWith(prefix)) removeMatching(key, record, pending);
    }
  }
}

/** Set the explicit action chosen on the displayed revision, even if reads fail. */
export function setDependentInspected(
  caller: string,
  correction: string,
  dependentKey: string,
  revision: string,
  inspected: boolean,
): boolean {
  if (!caller || !correction || !isValidDependentKey(dependentKey) || !isValidRevision(revision))
    return false;
  const key = dependentStorageKey(caller, correction, dependentKey);
  const record: StoredRecord = { v: 1, t: nextTimestamp(), r: revision };
  if (inspected && utf8Bytes(key) + utf8Bytes(JSON.stringify(record)) > MAX_STORAGE_BYTES)
    return false;
  retryRemovals(caller, correction);
  let accepted = true;
  if (inspected) {
    try {
      accepted = saveMark(key, record);
      marks.delete(key);
      for (const pending of pendingRemovals) pending.delete(key);
    } catch {
      remember(marks, key, record);
    }
  } else {
    forgetMark(key, record);
  }
  emit();
  return accepted;
}

/**
 * Convenience helper that toggles a dependent at `revision` using the current readable state.
 * UI controls should prefer `setDependentInspected` with the explicit intended boolean.
 */
export function toggleDependentInspected(
  caller: string,
  correction: string,
  dependentKey: string,
  revision: string,
): void {
  if (!caller || !correction || !isValidDependentKey(dependentKey) || !isValidRevision(revision))
    return;
  const current = readInspected(caller, correction);
  setDependentInspected(
    caller,
    correction,
    dependentKey,
    revision,
    own(current, dependentKey) !== revision,
  );
}

/** Clear only the revisions the user saw, including marks outside loaded pages. */
export function clearCorrectionProgress(
  caller: string,
  correction: string,
  expected: InspectedMap = readInspected(caller, correction),
): void {
  if (!caller || !correction) return;
  retryRemovals(caller, correction);
  for (const [dependentKey, revision] of Object.entries(expected)) {
    if (!isValidDependentKey(dependentKey) || !isValidRevision(revision)) continue;
    const key = dependentStorageKey(caller, correction, dependentKey);
    forgetMark(key, { v: 1, t: nextTimestamp(), r: revision });
  }
  emit();
}

/** Simulate closing the page without clearing browser storage. */
export function resetImpactProgress(): void {
  marks.clear();
  for (const pending of pendingRemovals) pending.clear();
  lastTime = 0;
  emit();
}

export interface ImpactProgressHandle {
  inspected: InspectedMap;
  /** False when browser storage is unreadable or refused a write for this correction. */
  kept: boolean;
  setInspected: (dependentKey: string, revision: string, checked: boolean) => void;
  clear: (expected: InspectedMap) => void;
}

/** React hook for personal correction-impact progress in this browser. */
export function useImpactProgress(
  session: Pick<Session, 'mode' | 'caller'>,
  scope: CorrectionScope,
): ImpactProgressHandle {
  const caller = callerKey(session);
  const correction = correctionKey(scope);
  const [rejected, setRejected] = useState(false);
  const snapshot = useSyncExternalStore(
    subscribe,
    useCallback(() => JSON.stringify(readProgress(caller, correction)), [caller, correction]),
  );
  const { inspected, kept } = useMemo(
    () => JSON.parse(snapshot) as Pick<ImpactProgressHandle, 'inspected' | 'kept'>,
    [snapshot],
  );
  const setInspected = useCallback(
    (dependentKey: string, revision: string, checked: boolean) => {
      setRejected(!setDependentInspected(caller, correction, dependentKey, revision, checked));
    },
    [caller, correction],
  );
  const clear = useCallback(
    (expected: InspectedMap) => {
      clearCorrectionProgress(caller, correction, expected);
      setRejected(false);
    },
    [caller, correction],
  );
  return { inspected, kept: kept && !rejected, setInspected, clear };
}
