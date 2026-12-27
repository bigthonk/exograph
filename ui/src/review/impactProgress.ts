// Personal browser-only progress for checking dependents of a correction.
// Stored in `localStorage` as one key per (caller, correction) under
// `exograph.review.impact.1.`, so different callers and different corrections
// never overwrite each other's keys. Keyed by caller, project (vault),
// correction and dependent revision (SHA-256 checksum). No note text, line text,
// titles or tokens are stored, and nothing is written to the server.

import { useCallback, useMemo, useSyncExternalStore } from 'react';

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

interface StoredEntry {
  v: 1;
  t: number;
  items: Record<string, string>;
}

interface PendingBucket {
  caller: string;
  correction: string;
  t: number;
  /** Dependent key -> revision (mark inspected) or null (mark unresolved). */
  ops: Map<string, string | null>;
}

type KeyRead = { ok: true; entry: StoredEntry | null } | { ok: false };

const encoder = new TextEncoder();

export function utf8Bytes(text: string): number {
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

/** Storage key for one `(caller, correction)` bucket. */
export function progressStorageKey(caller: string, correction: string): string {
  return `${STORAGE_PREFIX}${caller}\n${correction}`;
}

function parseStorageKey(key: string): { caller: string; correction: string } | null {
  if (!key.startsWith(STORAGE_PREFIX)) return null;
  const rest = key.slice(STORAGE_PREFIX.length);
  const sep = rest.indexOf('\n');
  if (sep <= 0 || sep === rest.length - 1) return null;
  if (rest.indexOf('\n', sep + 1) !== -1) return null;
  return { caller: rest.slice(0, sep), correction: rest.slice(sep + 1) };
}

/** Validates that a dependent key holds only `[notePath, lineId | lineSpan | null]`. */
export function isValidDependentKey(key: string): boolean {
  try {
    const parsed: unknown = JSON.parse(key);
    if (!Array.isArray(parsed) || parsed.length !== 2) return false;
    const [note, target] = parsed as [unknown, unknown];
    if (typeof note !== 'string' || !isValidNotePath(note)) return false;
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

function parseItems(value: unknown): Record<string, string> {
  if (!isRecord(value)) return {};
  const entries: Array<[string, string]> = [];
  for (const [depKey, rev] of Object.entries(value)) {
    if (isValidDependentKey(depKey) && typeof rev === 'string' && isValidRevision(rev)) {
      entries.push([depKey, rev]);
    }
  }
  return Object.fromEntries(entries.slice(-MAX_DEPENDENTS));
}

function parseEntry(raw: string | null): StoredEntry | null {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed['v'] !== 1) return null;
    const t = typeof parsed['t'] === 'number' && Number.isFinite(parsed['t']) ? parsed['t'] : 0;
    const items = parseItems(parsed['items']);
    if (Object.keys(items).length === 0) return null;
    return { v: 1, t, items };
  } catch {
    return null;
  }
}

function withEntry<T>(
  record: Readonly<Record<string, T>>,
  key: string,
  value: T,
  max: number,
): Record<string, T> {
  const others = Object.entries(record).filter(([k]) => k !== key);
  return Object.fromEntries([...others, [key, value] as const].slice(-max));
}

function withoutEntry<T>(record: Readonly<Record<string, T>>, key: string): Record<string, T> {
  return Object.fromEntries(Object.entries(record).filter(([k]) => k !== key));
}

function fitEntryToBudget(key: string, t: number, items: Record<string, string>): string | null {
  let current = items;
  let serialized = JSON.stringify({ v: 1, t, items: current });
  while (utf8Bytes(key) + utf8Bytes(serialized) > MAX_STORAGE_BYTES) {
    const oldest = Object.keys(current)[0];
    if (!oldest) return null;
    current = withoutEntry(current, oldest);
    if (Object.keys(current).length === 0) return null;
    serialized = JSON.stringify({ v: 1, t, items: current });
  }
  return serialized;
}

// Per-(caller, correction) ops that could not yet be persisted to `localStorage`.
// Strictly bounded so sustained storage failure never grows unboundedly in memory.
const pending = new Map<string, PendingBucket>();
let storageKept = true;
const listeners = new Set<() => void>();

function readKeyPersistent(key: string): KeyRead {
  try {
    return { ok: true, entry: parseEntry(window.localStorage.getItem(key)) };
  } catch {
    return { ok: false };
  }
}

function pendingBucketBytes(key: string, bucket: PendingBucket): number {
  return utf8Bytes(key) + utf8Bytes(JSON.stringify(Object.fromEntries(bucket.ops)));
}

function boundPending(protectedKey: string): void {
  // 1. Bound ops per bucket.
  for (const bucket of pending.values()) {
    while (bucket.ops.size > MAX_DEPENDENTS) {
      const oldest = bucket.ops.keys().next().value;
      if (oldest === undefined) break;
      bucket.ops.delete(oldest);
    }
  }
  // 2. Bound corrections per caller.
  const byCaller = new Map<string, Array<{ key: string; t: number }>>();
  for (const [key, bucket] of pending) {
    const list = byCaller.get(bucket.caller) ?? [];
    list.push({ key, t: bucket.t });
    byCaller.set(bucket.caller, list);
  }
  for (const list of byCaller.values()) {
    if (list.length <= MAX_CORRECTIONS) continue;
    list.sort((a, b) => a.t - b.t);
    for (const item of list.slice(0, list.length - MAX_CORRECTIONS)) {
      if (item.key !== protectedKey) pending.delete(item.key);
    }
  }
  // 3. Bound callers across pending.
  const callerRecency = new Map<string, { t: number; keys: string[] }>();
  for (const [key, bucket] of pending) {
    const info = callerRecency.get(bucket.caller) ?? { t: bucket.t, keys: [] };
    info.t = Math.max(info.t, bucket.t);
    info.keys.push(key);
    callerRecency.set(bucket.caller, info);
  }
  if (callerRecency.size > MAX_CALLERS) {
    const sorted = [...callerRecency.entries()].sort((a, b) => a[1].t - b[1].t);
    for (const [, info] of sorted.slice(0, callerRecency.size - MAX_CALLERS)) {
      for (const k of info.keys) {
        if (k !== protectedKey) pending.delete(k);
      }
    }
  }
  // 4. Bound total UTF-8 bytes across pending.
  let totalBytes = 0;
  for (const [key, bucket] of pending) totalBytes += pendingBucketBytes(key, bucket);
  if (totalBytes <= MAX_STORAGE_BYTES) return;
  const oldestFirst = [...pending.entries()].sort((a, b) => a[1].t - b[1].t);
  for (const [key, bucket] of oldestFirst) {
    if (totalBytes <= MAX_STORAGE_BYTES) break;
    if (key === protectedKey) continue;
    totalBytes -= pendingBucketBytes(key, bucket);
    pending.delete(key);
  }
  const kept = pending.get(protectedKey);
  while (kept && totalBytes > MAX_STORAGE_BYTES && kept.ops.size > 0) {
    const oldest = kept.ops.keys().next().value;
    if (oldest === undefined) break;
    kept.ops.delete(oldest);
    totalBytes = pendingBucketBytes(protectedKey, kept);
  }
  if (kept && kept.ops.size === 0) pending.delete(protectedKey);
}

function prunePersistentBudget(protectedKey: string): void {
  try {
    interface Meta {
      key: string;
      caller: string;
      t: number;
      bytes: number;
    }
    const allKeys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i++) {
      const key = window.localStorage.key(i);
      if (key) allKeys.push(key);
    }
    const records: Meta[] = [];
    for (const key of allKeys) {
      const parsedKey = parseStorageKey(key);
      if (!parsedKey) continue;
      const raw = window.localStorage.getItem(key);
      const entry = parseEntry(raw);
      if (!entry || raw === null) {
        window.localStorage.removeItem(key);
        continue;
      }
      records.push({
        key,
        caller: parsedKey.caller,
        t: entry.t,
        bytes: utf8Bytes(key) + utf8Bytes(raw),
      });
    }
    const removed = new Set<string>();
    const drop = (record: Meta) => {
      if (record.key === protectedKey || removed.has(record.key)) return;
      removed.add(record.key);
      window.localStorage.removeItem(record.key);
    };

    // 1. Per-caller correction cap.
    const byCaller = new Map<string, Meta[]>();
    for (const r of records) {
      const list = byCaller.get(r.caller) ?? [];
      list.push(r);
      byCaller.set(r.caller, list);
    }
    for (const list of byCaller.values()) {
      if (list.length <= MAX_CORRECTIONS) continue;
      list.sort((a, b) => a.t - b.t);
      for (const r of list.slice(0, list.length - MAX_CORRECTIONS)) drop(r);
    }

    // 2. Caller count cap.
    const callerLatest = new Map<string, { t: number; items: Meta[] }>();
    for (const r of records) {
      if (removed.has(r.key)) continue;
      const info = callerLatest.get(r.caller) ?? { t: r.t, items: [] };
      info.t = Math.max(info.t, r.t);
      info.items.push(r);
      callerLatest.set(r.caller, info);
    }
    if (callerLatest.size > MAX_CALLERS) {
      const sorted = [...callerLatest.entries()].sort((a, b) => a[1].t - b[1].t);
      for (const [, info] of sorted.slice(0, callerLatest.size - MAX_CALLERS)) {
        for (const r of info.items) drop(r);
      }
    }

    // 3. Total UTF-8 byte budget across all keys and values.
    const remaining = records.filter((r) => !removed.has(r.key)).sort((a, b) => a.t - b.t);
    let totalBytes = remaining.reduce((sum, r) => sum + r.bytes, 0);
    for (const r of remaining) {
      if (totalBytes <= MAX_STORAGE_BYTES) break;
      if (r.key === protectedKey) continue;
      drop(r);
      totalBytes -= r.bytes;
    }
  } catch {
    // Best-effort pruning; the active key was already persisted.
  }
}

function applyOps(
  base: Readonly<Record<string, string>>,
  ops: ReadonlyMap<string, string | null> | undefined,
): Record<string, string> {
  let next: Record<string, string> = { ...base };
  if (!ops) return next;
  for (const [depKey, value] of ops) {
    if (value === null) next = withoutEntry(next, depKey);
    else if (isValidDependentKey(depKey) && isValidRevision(value))
      next = withEntry(next, depKey, value, MAX_DEPENDENTS);
  }
  return next;
}

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key !== null && !event.key.startsWith(STORAGE_PREFIX)) return;
    listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

function flushBucket(key: string): boolean {
  const bucket = pending.get(key);
  if (!bucket) return true;
  const persistent = readKeyPersistent(key);
  if (!persistent.ok) return false;
  const merged = applyOps(persistent.entry?.items ?? {}, bucket.ops);
  const t = nextTimestamp();
  try {
    if (Object.keys(merged).length === 0) {
      window.localStorage.removeItem(key);
    } else {
      const serialized = fitEntryToBudget(key, t, merged);
      if (serialized === null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, serialized);
    }
    pending.delete(key);
    prunePersistentBudget(key);
    return true;
  } catch {
    return false;
  }
}

function flushPending(activeKey: string): void {
  let allSaved = flushBucket(activeKey);
  if (allSaved) {
    for (const key of [...pending.keys()]) {
      if (!flushBucket(key)) {
        allSaved = false;
        break;
      }
    }
  }
  if (!allSaved) boundPending(activeKey);
  storageKept = allSaved && pending.size === 0;
  emit();
}

function ensureBucket(caller: string, correction: string): { key: string; bucket: PendingBucket } {
  const key = progressStorageKey(caller, correction);
  let bucket = pending.get(key);
  if (!bucket) {
    bucket = { caller, correction, t: nextTimestamp(), ops: new Map() };
    pending.set(key, bucket);
  } else {
    bucket.t = nextTimestamp();
  }
  return { key, bucket };
}

/** Reads the saved inspected-revision map for one caller and correction. */
export function readInspected(caller: string, correction: string): InspectedMap {
  if (!caller || !correction) return {};
  const key = progressStorageKey(caller, correction);
  const persistent = readKeyPersistent(key);
  const base = persistent.ok ? (persistent.entry?.items ?? {}) : {};
  return applyOps(base, pending.get(key)?.ops);
}

/** Explicitly sets a dependent's inspected state (`true` saves `revision`, `false` unmarks it). */
export function setDependentInspected(
  caller: string,
  correction: string,
  dependentKey: string,
  revision: string,
  inspected: boolean,
): void {
  if (!caller || !correction || !isValidDependentKey(dependentKey)) return;
  if (inspected && !isValidRevision(revision)) return;
  const { key, bucket } = ensureBucket(caller, correction);
  bucket.ops.delete(dependentKey);
  bucket.ops.set(dependentKey, inspected ? revision : null);
  flushPending(key);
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
 * Clears the given `knownKeys` (or all currently readable keys when omitted) for one
 * caller and correction, without touching other callers or newer keys from another tab.
 */
export function clearCorrectionProgress(
  caller: string,
  correction: string,
  knownKeys?: readonly string[],
): void {
  if (!caller || !correction) return;
  const key = progressStorageKey(caller, correction);
  const existingPending = pending.get(key);
  const targets = new Set<string>(knownKeys ?? Object.keys(readInspected(caller, correction)));
  if (existingPending) {
    for (const [depKey, value] of existingPending.ops) {
      if (value !== null) targets.add(depKey);
    }
  }
  if (targets.size === 0) return;
  const { bucket } = ensureBucket(caller, correction);
  for (const depKey of targets) {
    if (!isValidDependentKey(depKey)) continue;
    bucket.ops.delete(depKey);
    bucket.ops.set(depKey, null);
  }
  flushPending(key);
}

/** For tests: clears in-page fallback state after simulating storage failure. */
export function resetImpactProgress(): void {
  pending.clear();
  storageKept = true;
  emit();
}

export interface ImpactProgressHandle {
  inspected: InspectedMap;
  /** False when browser storage is unreadable or refused a write: progress lasts only in-page. */
  kept: boolean;
  setInspected: (dependentKey: string, revision: string, checked: boolean) => void;
  clear: (knownKeys: readonly string[]) => void;
}

/** React hook for personal correction-impact progress in this browser. */
export function useImpactProgress(
  session: Pick<Session, 'mode' | 'caller'>,
  scope: CorrectionScope,
): ImpactProgressHandle {
  const caller = callerKey(session);
  const correction = correctionKey(scope);
  const key = progressStorageKey(caller, correction);
  const snapshot = useSyncExternalStore(
    subscribe,
    useCallback(() => JSON.stringify(readInspected(caller, correction)), [caller, correction]),
  );
  const kept = useSyncExternalStore(
    subscribe,
    useCallback(() => storageKept && readKeyPersistent(key).ok, [key]),
  );
  const inspected = useMemo(() => parseItems(JSON.parse(snapshot) as unknown), [snapshot]);
  const setInspected = useCallback(
    (dependentKey: string, revision: string, checked: boolean) => {
      setDependentInspected(caller, correction, dependentKey, revision, checked);
    },
    [caller, correction],
  );
  const clear = useCallback(
    (knownKeys: readonly string[]) => {
      clearCorrectionProgress(caller, correction, knownKeys);
    },
    [caller, correction],
  );
  return { inspected, kept, setInspected, clear };
}
