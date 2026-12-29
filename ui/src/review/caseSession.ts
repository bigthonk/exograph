// Browser-local presentation and exposure tracking for decision review.
//
// Strictly separate from:
// 1. Service verdicts (POST/GET /api/cases/review(s)) — verdicts are NEVER stored here.
// 2. Personal inspection progress (impactProgress.ts) — inspection stays independent.
//
// Stores only opaque 64-hex candidate handles per (caller, project, scope, event):
// - `order`: assigned presentation order preserved across interruptions and reloads
// - `shown`: candidate handles actually displayed to the reviewer (separate from verdicts)
// - `skipped`: candidate handles explicitly skipped locally (still unreviewed on server)
// - `active`: optional last-focused candidate handle for resuming interrupted reviews
//
// No note text, paths, titles, verdicts, evidence bodies or tokens are ever stored.

import { useCallback, useMemo, useState, useSyncExternalStore } from 'react';

import { isCaseHandle } from '../api/cases';
import type { Session } from '../api/generated';
import { callerKey } from './impactProgress';

export const CASE_SESSION_PREFIX = 'exograph.review.case-session.1.';
export const MAX_CASE_CALLERS = 20;
export const MAX_CASES_PER_CALLER = 100;
/** Matches the service's hard per-batch event bound so normal cases never truncate. */
export const MAX_HANDLES_PER_CASE = 4096;
export const MAX_CASE_SESSION_BYTES = 1024 * 1024;

export interface CaseSessionScope {
  project: string;
  scope: string;
  event: string;
}

export interface CaseSessionState {
  order: readonly string[];
  shown: readonly string[];
  skipped: readonly string[];
  active?: string;
}

interface StoredCaseSession {
  v: 1;
  t: number;
  order: string[];
  shown: string[];
  skipped: string[];
  active?: string;
}

export interface CaseSessionWriteResult {
  /** False when browser storage was unavailable or refused the write. */
  kept: boolean;
  /** True when one or more handles could not be stored because MAX_HANDLES_PER_CASE was reached. */
  truncated: boolean;
  /** True when the requested update was applied (false when rejected due to cap or invalid input). */
  applied: boolean;
}

const EMPTY_STATE: CaseSessionState = { order: [], shown: [], skipped: [] };

const encoder = new TextEncoder();
const utf8Bytes = (text: string) => encoder.encode(text).byteLength;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

let lastTime = 0;
function nextTimestamp(): number {
  lastTime = Math.max(Date.now(), lastTime + 1);
  return lastTime;
}

export function caseSessionScopeKey({ project, scope, event }: CaseSessionScope): string {
  return JSON.stringify([project, scope, event]);
}

export function caseSessionStorageKey(caller: string, scopeKey: string): string {
  return `${CASE_SESSION_PREFIX}${caller}\n${scopeKey}`;
}

function parseStorageKey(key: string): { caller: string; scopeKey: string } | null {
  if (!key.startsWith(CASE_SESSION_PREFIX)) return null;
  const split = key.slice(CASE_SESSION_PREFIX.length).indexOf('\n');
  if (split <= 0) return null;
  const caller = key.slice(CASE_SESSION_PREFIX.length, CASE_SESSION_PREFIX.length + split);
  const scopeKey = key.slice(CASE_SESSION_PREFIX.length + split + 1);
  if (!caller || !scopeKey) return null;
  return { caller, scopeKey };
}

function sanitizeHandles(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of value) {
    if (!isCaseHandle(item)) return null;
    if (seen.has(item)) continue;
    seen.add(item);
    out.push(item);
    if (out.length >= MAX_HANDLES_PER_CASE) break;
  }
  return out;
}

function parseSession(raw: string | null): StoredCaseSession | null {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed['v'] !== 1) return null;
    const order = sanitizeHandles(parsed['order']);
    const shown = sanitizeHandles(parsed['shown']);
    const skipped = sanitizeHandles(parsed['skipped']);
    if (!order || !shown || !skipped) return null;
    const t = typeof parsed['t'] === 'number' && Number.isFinite(parsed['t']) ? parsed['t'] : 0;
    const active = parsed['active'];
    if (active !== undefined && !isCaseHandle(active)) return null;
    return { v: 1, t, order, shown, skipped, ...(active ? { active } : {}) };
  } catch {
    return null;
  }
}

// In-page fallback when browser storage is blocked or full.
const memoryFallback = new Map<string, StoredCaseSession>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key.startsWith(CASE_SESSION_PREFIX)) listener();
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

function prune(entries: Entry[], latest: string, drop: (key: string) => void): void {
  const callers = new Map<string, number>();
  let bytes = 0;
  entries.sort((a, b) => Number(b.key === latest) - Number(a.key === latest) || b.t - a.t);
  for (const entry of entries) {
    const parsed = parseStorageKey(entry.key);
    if (!parsed || bytes + entry.bytes > MAX_CASE_SESSION_BYTES) {
      drop(entry.key);
      continue;
    }
    const count = callers.get(parsed.caller) ?? 0;
    if (
      (!callers.has(parsed.caller) && callers.size >= MAX_CASE_CALLERS) ||
      count >= MAX_CASES_PER_CALLER
    ) {
      drop(entry.key);
      continue;
    }
    bytes += entry.bytes;
    callers.set(parsed.caller, count + 1);
  }
}

function rememberFallback(key: string, record: StoredCaseSession): void {
  memoryFallback.set(key, record);
  const entries = Array.from(memoryFallback, ([k, value]) => ({
    key: k,
    t: value.t,
    bytes: utf8Bytes(k) + utf8Bytes(JSON.stringify(value)),
  }));
  prune(entries, key, (victim) => memoryFallback.delete(victim));
}

function saveToStorage(key: string, record: StoredCaseSession): boolean {
  const storage = window.localStorage;
  const entries: Entry[] = [];
  const corrupt: string[] = [];
  for (let i = 0; i < storage.length; i++) {
    const other = storage.key(i);
    if (!other?.startsWith(CASE_SESSION_PREFIX) || other === key) continue;
    const raw = storage.getItem(other);
    const value = parseSession(raw);
    if (value && raw) {
      entries.push({ key: other, t: value.t, bytes: utf8Bytes(other) + utf8Bytes(raw) });
    } else if (raw !== null) {
      corrupt.push(other);
    }
  }
  for (const victim of corrupt) {
    if (!parseSession(storage.getItem(victim))) storage.removeItem(victim);
  }
  const raw = JSON.stringify(record);
  if (utf8Bytes(key) + utf8Bytes(raw) > MAX_CASE_SESSION_BYTES) return false;
  entries.push({ key, t: record.t, bytes: utf8Bytes(key) + utf8Bytes(raw) });
  storage.setItem(key, raw);
  try {
    prune(entries, key, (victim) => storage.removeItem(victim));
    return true;
  } catch {
    return false;
  }
}

function readRaw(caller: string, scopeKey: string): { state: StoredCaseSession; kept: boolean } {
  const key = caseSessionStorageKey(caller, scopeKey);
  let stored: StoredCaseSession | null = null;
  let kept = true;
  try {
    const raw = window.localStorage.getItem(key);
    if (raw !== null) {
      stored = parseSession(raw);
      if (!stored) kept = false;
    }
  } catch {
    kept = false;
  }
  const fallback = memoryFallback.get(key);
  if (fallback && (!stored || fallback.t >= stored.t)) {
    return { state: fallback, kept: false };
  }
  return {
    state: stored ?? { v: 1, t: 0, order: [], shown: [], skipped: [] },
    kept,
  };
}

function updateSession(
  caller: string,
  scopeKey: string,
  mutate: (current: StoredCaseSession) => {
    next: StoredCaseSession | null;
    truncated: boolean;
    applied: boolean;
  },
): CaseSessionWriteResult {
  if (!caller || !scopeKey) return { kept: false, truncated: false, applied: false };
  const key = caseSessionStorageKey(caller, scopeKey);
  const { state, kept: readKept } = readRaw(caller, scopeKey);
  const { next, truncated, applied } = mutate(state);
  if (!next) return { kept: readKept, truncated, applied };
  const stamped: StoredCaseSession = {
    v: 1,
    t: nextTimestamp(),
    order: next.order.slice(0, MAX_HANDLES_PER_CASE),
    shown: next.shown.slice(0, MAX_HANDLES_PER_CASE),
    skipped: next.skipped.slice(0, MAX_HANDLES_PER_CASE),
    ...(next.active ? { active: next.active } : {}),
  };
  let kept = false;
  try {
    kept = saveToStorage(key, stamped);
    if (kept) {
      memoryFallback.delete(key);
    } else {
      rememberFallback(key, stamped);
    }
  } catch {
    rememberFallback(key, stamped);
  }
  emit();
  return { kept, truncated, applied };
}

function appendUniqueHandles(
  existing: readonly string[],
  incoming: readonly string[],
): { list: string[]; truncated: boolean } {
  const seen = new Set(existing);
  const next = [...existing];
  let truncated = false;
  for (const handle of incoming) {
    if (!isCaseHandle(handle) || seen.has(handle)) continue;
    if (next.length >= MAX_HANDLES_PER_CASE) {
      truncated = true;
      continue;
    }
    seen.add(handle);
    next.push(handle);
  }
  return { list: next, truncated };
}

export function readCaseSession(
  caller: string,
  scopeKey: string,
): { session: CaseSessionState; kept: boolean } {
  if (!caller || !scopeKey) return { session: EMPTY_STATE, kept: true };
  const { state, kept } = readRaw(caller, scopeKey);
  return {
    session: {
      order: state.order,
      shown: state.shown,
      skipped: state.skipped,
      ...(state.active ? { active: state.active } : {}),
    },
    kept,
  };
}

/**
 * Preserves the assigned presentation order for a case across interruptions and reloads.
 * Existing handles keep their exact positions; newly loaded handles are appended.
 */
export function recordAssignedOrder(
  caller: string,
  scopeKey: string,
  handles: readonly string[],
): CaseSessionWriteResult {
  return updateSession(caller, scopeKey, (current) => {
    const { list: order, truncated } = appendUniqueHandles(current.order, handles);
    if (order.length === current.order.length) {
      return { next: null, truncated, applied: !truncated };
    }
    return { next: { ...current, order }, truncated, applied: true };
  });
}

/**
 * Records which candidates were actually displayed to the reviewer, strictly separate
 * from verdicts and personal inspection progress.
 */
export function recordShownCandidates(
  caller: string,
  scopeKey: string,
  handles: readonly string[],
): CaseSessionWriteResult {
  return updateSession(caller, scopeKey, (current) => {
    const orderRes = appendUniqueHandles(current.order, handles);
    const shownRes = appendUniqueHandles(current.shown, handles);
    const truncated = orderRes.truncated || shownRes.truncated;
    if (
      orderRes.list.length === current.order.length &&
      shownRes.list.length === current.shown.length
    ) {
      return { next: null, truncated, applied: !truncated };
    }
    return {
      next: { ...current, order: orderRes.list, shown: shownRes.list },
      truncated,
      applied: true,
    };
  });
}

/**
 * Records or clears a local skip on a candidate. Never submits a verdict.
 * Reports `applied: false, truncated: true` if MAX_HANDLES_PER_CASE blocks recording.
 */
export function setCandidateSkipped(
  caller: string,
  scopeKey: string,
  handle: string,
  skipped: boolean,
): CaseSessionWriteResult {
  if (!isCaseHandle(handle)) return { kept: false, truncated: false, applied: false };
  return updateSession(caller, scopeKey, (current) => {
    const has = current.skipped.includes(handle);
    if (has === skipped) return { next: null, truncated: false, applied: true };
    if (skipped) {
      const added = appendUniqueHandles(current.skipped, [handle]);
      if (added.truncated) {
        return { next: null, truncated: true, applied: false };
      }
      return { next: { ...current, skipped: added.list }, truncated: false, applied: true };
    }
    return {
      next: { ...current, skipped: current.skipped.filter((h) => h !== handle) },
      truncated: false,
      applied: true,
    };
  });
}

/**
 * Records the last focused candidate handle to help resume an interrupted review.
 */
export function setActiveCandidate(
  caller: string,
  scopeKey: string,
  handle: string | undefined,
): CaseSessionWriteResult {
  if (handle !== undefined && !isCaseHandle(handle)) {
    return { kept: false, truncated: false, applied: false };
  }
  return updateSession(caller, scopeKey, (current) => {
    if (current.active === handle) return { next: null, truncated: false, applied: true };
    const next: StoredCaseSession = {
      v: 1,
      t: current.t,
      order: current.order,
      shown: current.shown,
      skipped: current.skipped,
      ...(handle ? { active: handle } : {}),
    };
    return { next, truncated: false, applied: true };
  });
}

/**
 * Applies the persisted presentation order to loaded candidates. Handles already in
 * `order` appear first in their assigned order; any newly arrived handles follow in
 * arrival order.
 */
export function applyPresentationOrder<T extends { candidate: { revision: { handle: string } } }>(
  items: readonly T[],
  order: readonly string[],
): T[] {
  if (order.length === 0) return [...items];
  const rank = new Map<string, number>();
  for (let i = 0; i < order.length; i++) {
    const handle = order[i];
    if (handle !== undefined && !rank.has(handle)) rank.set(handle, i);
  }
  return items
    .map((item, idx) => ({ item, idx, pos: rank.get(item.candidate.revision.handle) }))
    .sort((a, b) => {
      if (a.pos !== undefined && b.pos !== undefined) return a.pos - b.pos;
      if (a.pos !== undefined) return -1;
      if (b.pos !== undefined) return 1;
      return a.idx - b.idx;
    })
    .map((entry) => entry.item);
}

/** Resets in-memory fallback state between tests without clearing localStorage. */
export function resetCaseSession(): void {
  memoryFallback.clear();
  lastTime = 0;
  emit();
}

export interface CaseSessionHandle {
  session: CaseSessionState;
  kept: boolean;
  /** True when a local presentation/shown/skip update hit MAX_HANDLES_PER_CASE. */
  truncated: boolean;
  recordOrder: (handles: readonly string[]) => CaseSessionWriteResult;
  recordShown: (handles: readonly string[]) => CaseSessionWriteResult;
  setSkipped: (handle: string, skipped: boolean) => CaseSessionWriteResult;
  setActive: (handle: string | undefined) => CaseSessionWriteResult;
}

export function useCaseSession(
  userSession: Pick<Session, 'mode' | 'caller'>,
  scope: CaseSessionScope | null,
): CaseSessionHandle {
  const caller = callerKey(userSession);
  const scopeKey = scope ? caseSessionScopeKey(scope) : '';
  const [truncated, setTruncated] = useState(false);
  const snapshot = useSyncExternalStore(
    subscribe,
    useCallback(() => JSON.stringify(readCaseSession(caller, scopeKey)), [caller, scopeKey]),
  );
  const { session, kept } = useMemo(
    () => JSON.parse(snapshot) as { session: CaseSessionState; kept: boolean },
    [snapshot],
  );
  const recordOrder = useCallback(
    (handles: readonly string[]) => {
      if (!scopeKey) return { kept: true, truncated: false, applied: false };
      const res = recordAssignedOrder(caller, scopeKey, handles);
      if (res.truncated) setTruncated(true);
      return res;
    },
    [caller, scopeKey],
  );
  const recordShown = useCallback(
    (handles: readonly string[]) => {
      if (!scopeKey) return { kept: true, truncated: false, applied: false };
      const res = recordShownCandidates(caller, scopeKey, handles);
      if (res.truncated) setTruncated(true);
      return res;
    },
    [caller, scopeKey],
  );
  const setSkipped = useCallback(
    (handle: string, skipped: boolean) => {
      if (!scopeKey) return { kept: true, truncated: false, applied: false };
      const res = setCandidateSkipped(caller, scopeKey, handle, skipped);
      if (res.truncated) setTruncated(true);
      return res;
    },
    [caller, scopeKey],
  );
  const setActive = useCallback(
    (handle: string | undefined) => {
      if (!scopeKey) return { kept: true, truncated: false, applied: false };
      return setActiveCandidate(caller, scopeKey, handle);
    },
    [caller, scopeKey],
  );
  return { session, kept, truncated, recordOrder, recordShown, setSkipped, setActive };
}
