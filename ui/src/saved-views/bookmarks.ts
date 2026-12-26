import type { Session } from '../api/generated';
import { removeCheckpoint } from './checkpoint';

export interface Bookmark {
  id: string;
  name: string;
  fragment: string;
}

// One key per bookmark, so saving in a second tab cannot lose the first tab's
// work. Storage already separates origins. Keep different readers apart too.
function prefix({ mode, caller }: Session) {
  return 'exograph.views.1.' + JSON.stringify([mode, caller.actor, caller.chain]) + '.';
}

export function bookmarks(session: Session): Bookmark[] {
  const start = prefix(session);
  const items: Bookmark[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (!key?.startsWith(start)) continue;
    const id = key.slice(start.length);
    const raw = localStorage.getItem(key);
    if (!raw || !/^[a-f0-9-]{36}$/.test(id)) continue;
    try {
      const item: unknown = JSON.parse(raw);
      if (
        item &&
        typeof item === 'object' &&
        'name' in item &&
        typeof item.name === 'string' &&
        'fragment' in item &&
        typeof item.fragment === 'string'
      )
        items.push({ id, name: item.name, fragment: item.fragment });
    } catch {
      // One damaged bookmark need not hide the rest.
    }
  }
  return items.sort((a, b) => a.name.localeCompare(b.name));
}

export function save(session: Session, name: string, fragment: string) {
  localStorage.setItem(prefix(session) + crypto.randomUUID(), JSON.stringify({ name, fragment }));
}

/** Removes a bookmark and the checkpoint kept for it. */
export function forget(session: Session, id: string) {
  removeCheckpoint(id);
  localStorage.removeItem(prefix(session) + id);
}
