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
 * exact stored value, as this page had read it before the removal was asked.
 * There is no removal without it.
 */
interface Removal extends StoredRecord {
  saved: string;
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
// What this page last read of the saved checks of a caller and correction: the
// exact stored value of each, by dependent. Only a read of all of them counts.
// The most recently read corrections are kept.
const seen = new Map<string, ReadonlyMap<string, string>>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key.startsWith(STORAGE_PREFIX)) listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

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
    seen.delete(prefix);
    seen.set(prefix, stored);
    for (const oldest of seen.keys()) {
      if (seen.size <= MAX_CORRECTIONS) break;
      seen.delete(oldest);
    }
  } catch {
    kept = false;
  }
  for (const [key, removal] of removals) {
    if (!key.startsWith(prefix)) continue;
    const depKey = key.slice(prefix.length);
    // Hide the one saved record only.
    if (stored.get(depKey) === removal.saved) items.delete(depKey);
    kept = false;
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

// Remove the one saved record the removal is for. The stored value is compared
// again directly before the delete: a record saved again later differs from it,
// and stays. A failure is kept for a retry.
function removeMatching(key: string, removal: Removal) {
  try {
    const storage = window.localStorage;
    if (storage.getItem(key) === removal.saved) storage.removeItem(key);
    removals.delete(key);
  } catch {
    // A retry that fails again is already listed.
    if (removals.get(key) !== removal) remember(removals, key, removal);
  }
}

// Undo the checks of `expected`, dependent by revision. Each removal is for the
// stored value this page has read: now, or before if storage cannot be read
// now. A page that has never read the saved checks of this correction cannot
// tell what a removal would be for. It then removes nothing and keeps nothing
// for later, its temporary marks stay, and the answer is false.
function forget(caller: string, correction: string, expected: InspectedMap): boolean {
  const prefix = dependentStorageKey(caller, correction, '');
  readProgress(caller, correction);
  const read = seen.get(prefix);
  if (!read) return false;
  for (const [dependentKey, revision] of Object.entries(expected)) {
    if (!isValidDependentKey(dependentKey) || !isValidRevision(revision)) continue;
    const key = prefix + dependentKey;
    marks.delete(key);
    const saved = read.get(dependentKey);
    if (saved !== undefined && parseRecord(saved)?.r === revision)
      removeMatching(key, { v: 1, t: nextTimestamp(), r: revision, saved });
  }
  return true;
}

// Retry only removals for this caller and correction. A newer inspection,
// at another revision or at the same one, must survive recovery in a stale tab.
function retryRemovals(caller: string, correction: string) {
  const prefix = dependentStorageKey(caller, correction, '');
  for (const [key, removal] of removals) {
    if (key.startsWith(prefix)) removeMatching(key, removal);
  }
}

/**
 * Set the explicit action chosen on the displayed revision, even if reads fail.
 * False when a check was not saved, or when a mark could not be removed because
 * this page has not read the saved checks. That mark stays.
 */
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
      removals.delete(key);
      // What this page read before is out of date. It reads again, so that this
      // check can be undone during an outage. If it cannot, it knows no saved check.
      seen.delete(dependentStorageKey(caller, correction, ''));
      readProgress(caller, correction);
    } catch {
      remember(marks, key, record);
    }
  } else {
    accepted = forget(caller, correction, { [dependentKey]: revision });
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

/**
 * Clear only the revisions the user saw, including marks outside loaded pages.
 * False when nothing could be removed because this page has not read the saved
 * checks. Every mark then stays.
 */
export function clearCorrectionProgress(
  caller: string,
  correction: string,
  expected: InspectedMap = readInspected(caller, correction),
): boolean {
  if (!caller || !correction) return false;
  retryRemovals(caller, correction);
  const removed = forget(caller, correction, expected);
  emit();
  return removed;
}

/** Simulate closing the page without clearing browser storage. */
export function resetImpactProgress(): void {
  marks.clear();
  removals.clear();
  seen.clear();
  lastTime = 0;
  emit();
}

export interface ImpactProgressHandle {
  inspected: InspectedMap;
  /** False when browser storage is unreadable or refused a write for this correction. */
  kept: boolean;
  /**
   * False when the last "unresolved" or "clear" removed nothing because this page
   * has not read the saved checks of this correction. The marks stay.
   */
  removed: boolean;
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
  const [removed, setRemoved] = useState(true);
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
      const done = setDependentInspected(caller, correction, dependentKey, revision, checked);
      setRejected(checked && !done);
      setRemoved(checked || done);
    },
    [caller, correction],
  );
  const clear = useCallback(
    (expected: InspectedMap) => {
      setRemoved(clearCorrectionProgress(caller, correction, expected));
      setRejected(false);
    },
    [caller, correction],
  );
  return { inspected, kept: kept && !rejected, removed, setInspected, clear };
}
