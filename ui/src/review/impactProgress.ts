// Personal browser-only progress for checking dependents of a correction.
// Stored under one `localStorage` key (`exograph.review.impact`), keyed by
// caller, project (vault), correction and dependent revision. No note text,
// line text, titles or tokens are stored, and nothing is written to the server.

import { useCallback, useMemo, useSyncExternalStore } from 'react';

import type { Session } from '../api/generated';
import type { Dependent } from './impact';

export const STORAGE_KEY = 'exograph.review.impact';
export const MAX_CORRECTIONS = 100;
export const MAX_DEPENDENTS = 250;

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
  if (!revision) return 'pending';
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
    if (depKey && typeof rev === 'string' && rev !== '') entries.push([depKey, rev]);
  }
  return Object.fromEntries(entries.slice(-MAX_DEPENDENTS));
}

function parseStore(raw: string | null): StoredCallers {
  try {
    const parsed: unknown = JSON.parse(raw ?? 'null');
    if (!isRecord(parsed) || parsed['v'] !== 1 || !isRecord(parsed['callers'])) return {};
    const callers: StoredCallers = {};
    for (const [caller, corrections] of Object.entries(parsed['callers'])) {
      if (!caller || !isRecord(corrections)) continue;
      const cleanCorrections: Array<[string, Record<string, string>]> = [];
      for (const [correction, items] of Object.entries(corrections)) {
        if (!correction) continue;
        const cleanItems = parseItems(items);
        if (Object.keys(cleanItems).length > 0) cleanCorrections.push([correction, cleanItems]);
      }
      const bounded = cleanCorrections.slice(-MAX_CORRECTIONS);
      if (bounded.length > 0) callers[caller] = Object.fromEntries(bounded);
    }
    return callers;
  } catch {
    return {};
  }
}

// In-memory fallback only when `localStorage` throws; null in normal operation so
// `localStorage` stays the single source of truth across tabs and test cleanups.
let unsaved: string | null = null;
let storageKept = true;
const listeners = new Set<() => void>();

function readRaw(): string | null {
  if (unsaved !== null) return unsaved;
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function storageReadable(): boolean {
  try {
    window.localStorage.getItem(STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key !== null && event.key !== STORAGE_KEY) return;
    if (storageKept) unsaved = null;
    listener();
  };
  listeners.add(listener);
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

function writeStore(callers: StoredCallers): void {
  const empty = Object.keys(callers).length === 0;
  const serialized = JSON.stringify({ v: 1, callers });
  try {
    if (empty) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, serialized);
    unsaved = null;
    storageKept = true;
  } catch {
    unsaved = serialized;
    storageKept = false;
  }
  emit();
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

function updateCorrection(
  caller: string,
  correction: string,
  change: (current: Record<string, string>) => Record<string, string>,
): void {
  if (!caller || !correction) return;
  const callers = parseStore(readRaw());
  const callerCorrections = own(callers, caller) ?? {};
  const before = own(callerCorrections, correction) ?? {};
  const after = change(before);
  if (after === before) return;

  const nextCorrections =
    Object.keys(after).length === 0
      ? withoutEntry(callerCorrections, correction)
      : withEntry(callerCorrections, correction, after, MAX_CORRECTIONS);

  const nextCallers =
    Object.keys(nextCorrections).length === 0
      ? withoutEntry(callers, caller)
      : { ...callers, [caller]: nextCorrections };

  writeStore(nextCallers);
}

/** Reads the saved inspected-revision map for one caller and correction. */
export function readInspected(caller: string, correction: string): InspectedMap {
  if (!caller || !correction) return {};
  const callers = parseStore(readRaw());
  const callerCorrections = own(callers, caller);
  return (callerCorrections && own(callerCorrections, correction)) ?? {};
}

/** Explicitly marks a dependent inspected at `revision`, or unmarks it when already inspected at that revision. */
export function toggleDependentInspected(
  caller: string,
  correction: string,
  dependentKey: string,
  revision: string,
): void {
  if (!dependentKey || !revision) return;
  updateCorrection(caller, correction, (current) => {
    if (own(current, dependentKey) === revision) return withoutEntry(current, dependentKey);
    return withEntry(current, dependentKey, revision, MAX_DEPENDENTS);
  });
}

/** Clears this caller's saved progress for one correction without touching others. */
export function clearCorrectionProgress(caller: string, correction: string): void {
  updateCorrection(caller, correction, (current) =>
    Object.keys(current).length === 0 ? current : {},
  );
}

/** For tests: clears in-page fallback state after simulating storage failure. */
export function resetImpactProgress(): void {
  unsaved = null;
  storageKept = true;
  emit();
}

export interface ImpactProgressHandle {
  inspected: InspectedMap;
  /** False when browser storage refused a write: progress lasts only until the page closes. */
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
  const kept = useSyncExternalStore(subscribe, () => storageKept && storageReadable());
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
