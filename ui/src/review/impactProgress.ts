// Personal browser-only progress for checking dependents of a correction.
// Stored under one `localStorage` key (`exograph.review.impact`), keyed by
// caller, project (vault), correction and dependent revision. No note text,
// line text, titles or tokens are stored, and nothing is written to the server.

import { useCallback, useMemo, useSyncExternalStore } from 'react';

import type { Session } from '../api/generated';
import { isValidRevision, type Dependent } from './impact';

export const STORAGE_KEY = 'exograph.review.impact';
export const MAX_CALLERS = 20;
export const MAX_CORRECTIONS = 100;
export const MAX_DEPENDENTS = 250;
/** Total serialized storage budget across all callers and corrections (UTF-16 code units). */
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

type StoredCallers = Record<string, Record<string, Record<string, string>>>;
type PersistentRead = { ok: true; callers: StoredCallers } | { ok: false };

interface PendingDelta {
  cleared: boolean;
  /** Dependent key -> revision (mark inspected) or null (mark unresolved). */
  ops: Map<string, string | null>;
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

/** Status of a visible dependent against the caller's saved inspected revisions. */
export function dependentStatus(
  inspected: InspectedMap,
  dependentKey: string,
  revision: string,
): DependentStatus {
  if (!isValidRevision(revision)) return 'pending';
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

function parseItems(value: unknown): Record<string, string> {
  if (!isRecord(value)) return {};
  const entries: Array<[string, string]> = [];
  for (const [depKey, rev] of Object.entries(value)) {
    if (depKey && typeof rev === 'string' && isValidRevision(rev)) entries.push([depKey, rev]);
  }
  return Object.fromEntries(entries.slice(-MAX_DEPENDENTS));
}

function parseStore(raw: string | null): StoredCallers {
  try {
    const parsed: unknown = JSON.parse(raw ?? 'null');
    if (!isRecord(parsed) || parsed['v'] !== 1 || !isRecord(parsed['callers'])) return {};
    const callers: Array<[string, Record<string, Record<string, string>>]> = [];
    for (const [caller, corrections] of Object.entries(parsed['callers'])) {
      if (!caller || !isRecord(corrections)) continue;
      const cleanCorrections: Array<[string, Record<string, string>]> = [];
      for (const [correction, items] of Object.entries(corrections)) {
        if (!correction) continue;
        const cleanItems = parseItems(items);
        if (Object.keys(cleanItems).length > 0) cleanCorrections.push([correction, cleanItems]);
      }
      const bounded = cleanCorrections.slice(-MAX_CORRECTIONS);
      if (bounded.length > 0) callers.push([caller, Object.fromEntries(bounded)]);
    }
    return Object.fromEntries(callers.slice(-MAX_CALLERS));
  } catch {
    return {};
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

/**
 * Enforces count caps and the total serialized storage budget by evicting oldest
 * corrections/callers first (LRU), keeping the most recent caller/correction last.
 */
function enforceBudget(callers: StoredCallers): { callers: StoredCallers; serialized: string } {
  let current = callers;
  let serialized = JSON.stringify({ v: 1, callers: current });
  while (serialized.length > MAX_STORAGE_BYTES) {
    const callerNames = Object.keys(current);
    const oldestCaller = callerNames[0];
    if (!oldestCaller) break;
    const callerMap = own(current, oldestCaller) ?? {};
    const correctionNames = Object.keys(callerMap);
    const oldestCorrection = correctionNames[0];
    if (!oldestCorrection) {
      current = withoutEntry(current, oldestCaller);
    } else if (callerNames.length > 1 || correctionNames.length > 1) {
      const nextCorrections = withoutEntry(callerMap, oldestCorrection);
      current =
        Object.keys(nextCorrections).length === 0
          ? withoutEntry(current, oldestCaller)
          : { ...current, [oldestCaller]: nextCorrections };
    } else {
      // Only one caller and one correction remain; drop its oldest dependent.
      const items = own(callerMap, oldestCorrection) ?? {};
      const oldestDep = Object.keys(items)[0];
      if (!oldestDep) {
        current = {};
      } else {
        const nextItems = withoutEntry(items, oldestDep);
        current =
          Object.keys(nextItems).length === 0
            ? {}
            : { [oldestCaller]: { [oldestCorrection]: nextItems } };
      }
    }
    serialized = JSON.stringify({ v: 1, callers: current });
  }
  return { callers: current, serialized };
}

// Per-(caller, correction) deltas that could not yet be persisted to `localStorage`.
// Scoped to affected entries only so a failed write or read never snapshots or
// overwrites another caller's or tab's persistent progress when storage recovers.
const pending = new Map<string, Map<string, PendingDelta>>();
let storageKept = true;
const listeners = new Set<() => void>();

function readPersistent(): PersistentRead {
  try {
    return { ok: true, callers: parseStore(window.localStorage.getItem(STORAGE_KEY)) };
  } catch {
    return { ok: false };
  }
}

function getPending(caller: string, correction: string): PendingDelta | undefined {
  return pending.get(caller)?.get(correction);
}

function ensurePending(caller: string, correction: string): PendingDelta {
  let byCorrection = pending.get(caller);
  if (!byCorrection) {
    byCorrection = new Map();
    pending.set(caller, byCorrection);
  }
  let delta = byCorrection.get(correction);
  if (!delta) {
    delta = { cleared: false, ops: new Map() };
    byCorrection.set(correction, delta);
  }
  return delta;
}

function applyDelta(
  base: Readonly<Record<string, string>>,
  delta: PendingDelta | undefined,
): Record<string, string> {
  if (!delta) return { ...base };
  let next: Record<string, string> = delta.cleared ? {} : { ...base };
  for (const [depKey, value] of delta.ops) {
    if (value === null) next = withoutEntry(next, depKey);
    else next = withEntry(next, depKey, value, MAX_DEPENDENTS);
  }
  return next;
}

function mergePendingInto(base: StoredCallers): StoredCallers {
  let merged: StoredCallers = base;
  for (const [caller, byCorrection] of pending) {
    let callerMap = own(merged, caller) ?? {};
    for (const [correction, delta] of byCorrection) {
      const nextItems = applyDelta(own(callerMap, correction) ?? {}, delta);
      callerMap =
        Object.keys(nextItems).length === 0
          ? withoutEntry(callerMap, correction)
          : withEntry(callerMap, correction, nextItems, MAX_CORRECTIONS);
    }
    merged =
      Object.keys(callerMap).length === 0
        ? withoutEntry(merged, caller)
        : withEntry(merged, caller, callerMap, MAX_CALLERS);
  }
  return merged;
}

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key !== null && event.key !== STORAGE_KEY) return;
    listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

function flushPending(): void {
  const persistent = readPersistent();
  if (!persistent.ok) {
    storageKept = false;
    emit();
    return;
  }
  const merged = mergePendingInto(persistent.callers);
  const { callers, serialized } = enforceBudget(merged);
  const empty = Object.keys(callers).length === 0;
  try {
    if (empty) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, serialized);
    pending.clear();
    storageKept = true;
  } catch {
    storageKept = false;
  }
  emit();
}

/** Reads the saved inspected-revision map for one caller and correction. */
export function readInspected(caller: string, correction: string): InspectedMap {
  if (!caller || !correction) return {};
  const persistent = readPersistent();
  const base = persistent.ok ? (own(own(persistent.callers, caller) ?? {}, correction) ?? {}) : {};
  return applyDelta(base, getPending(caller, correction));
}

/** Explicitly marks a dependent inspected at `revision`, or unmarks it when already inspected at that revision. */
export function toggleDependentInspected(
  caller: string,
  correction: string,
  dependentKey: string,
  revision: string,
): void {
  if (!caller || !correction || !dependentKey || !isValidRevision(revision)) return;
  const current = readInspected(caller, correction);
  const unmark = own(current, dependentKey) === revision;
  const delta = ensurePending(caller, correction);
  // Move key to end of map to preserve insertion order.
  delta.ops.delete(dependentKey);
  delta.ops.set(dependentKey, unmark ? null : revision);
  flushPending();
}

/** Clears this caller's saved progress for one correction without touching others. */
export function clearCorrectionProgress(caller: string, correction: string): void {
  if (!caller || !correction) return;
  const current = readInspected(caller, correction);
  if (Object.keys(current).length === 0 && !getPending(caller, correction)) return;
  const delta = ensurePending(caller, correction);
  delta.cleared = true;
  delta.ops.clear();
  flushPending();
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
  toggle: (dependentKey: string, revision: string) => void;
  clear: () => void;
}

/** React hook for personal correction-impact progress in this browser. */
export function useImpactProgress(
  session: Pick<Session, 'mode' | 'caller'>,
  scope: CorrectionScope,
): ImpactProgressHandle {
  const caller = callerKey(session);
  const correction = correctionKey(scope);
  const snapshot = useSyncExternalStore(
    subscribe,
    useCallback(() => JSON.stringify(readInspected(caller, correction)), [caller, correction]),
  );
  const kept = useSyncExternalStore(subscribe, () => storageKept && readPersistent().ok);
  const inspected = useMemo(() => parseItems(JSON.parse(snapshot) as unknown), [snapshot]);
  const toggle = useCallback(
    (dependentKey: string, revision: string) => {
      toggleDependentInspected(caller, correction, dependentKey, revision);
    },
    [caller, correction],
  );
  const clear = useCallback(() => {
    clearCorrectionProgress(caller, correction);
  }, [caller, correction]);
  return { inspected, kept, toggle, clear };
}
