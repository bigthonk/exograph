import { useSyncExternalStore } from 'react';

import { isDay } from '../../briefing/time';
import { keyOf, type Ref } from './questions';

export interface Reminder extends Ref {
  until: string;
  revision: string;
}

export const storageKey = (viewer: string) => 'exograph.recap.deferred:' + viewer;
const changed = 'exograph:deferred';
// Briefing can ask to forget the reminders from outside the recap.
const failedClears = new Set<string>();

function snapshot(viewer: string) {
  try {
    return localStorage.getItem(storageKey(viewer)) ?? '[]';
  } catch {
    return null;
  }
}

function parse(text: string | null): Reminder[] | null {
  try {
    const rows: unknown = JSON.parse(text ?? 'null');
    if (!Array.isArray(rows)) return null;
    const result: Reminder[] = [];
    for (const row of rows as unknown[]) {
      if (!row || typeof row !== 'object') return null;
      const { vault, note, line, until, revision } = row as Partial<Reminder>;
      if (
        !vault ||
        typeof vault !== 'string' ||
        !note ||
        typeof note !== 'string' ||
        !line ||
        typeof line !== 'string' ||
        typeof until !== 'string' ||
        !isDay(until) ||
        typeof revision !== 'string' ||
        !revision
      )
        return null;
      result.push({ vault, note, line, until, revision });
    }
    return result;
  } catch {
    return null;
  }
}

export const reminders = (viewer: string) => parse(snapshot(viewer)) ?? [];

function store(viewer: string, rows: Reminder[]) {
  try {
    if (rows.length) localStorage.setItem(storageKey(viewer), JSON.stringify(rows));
    else localStorage.removeItem(storageKey(viewer));
    failedClears.delete(viewer);
    window.dispatchEvent(new Event(changed));
    return true;
  } catch {
    return false;
  }
}

export function clearReminders(viewer: string) {
  if (store(viewer, [])) return true;
  failedClears.add(viewer);
  window.dispatchEvent(new Event(changed));
  return false;
}

export function updateReminder(
  viewer: string,
  ref: Ref,
  save?: Pick<Reminder, 'until' | 'revision'>,
) {
  const rows = parse(snapshot(viewer));
  if (!rows) return false;
  const next = rows.filter((row) => keyOf(row) !== keyOf(ref));
  // Never serialize a Question, which also carries the text and citation titles.
  const { vault, note, line } = ref;
  if (save) next.push({ vault, note, line, until: save.until, revision: save.revision });
  return store(viewer, next);
}

function subscribe(listener: () => void) {
  window.addEventListener('storage', listener);
  window.addEventListener(changed, listener);
  return () => {
    window.removeEventListener('storage', listener);
    window.removeEventListener(changed, listener);
  };
}

export function useReminders(viewer: string) {
  return parse(useSyncExternalStore(subscribe, () => snapshot(viewer)));
}

export function useClearFailed(viewer: string) {
  return useSyncExternalStore(
    subscribe,
    () => failedClears.has(viewer) && snapshot(viewer) !== '[]',
  );
}
