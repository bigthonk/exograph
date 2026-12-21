// Notes opened this session, for the empty command palette (design spec section 5).
// Kept in memory only: the page stores theme, motion and shortcuts, nothing else.

export interface RecentNote {
  vault: string;
  note: string;
  title: string;
}

const MAX = 5;
let notes: RecentNote[] = [];
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

/** Records a note the person opened. The newest is first; at most five are kept. */
export function rememberNote(entry: RecentNote): void {
  const key = `${entry.vault}\n${entry.note}`;
  notes = [entry, ...notes.filter((item) => `${item.vault}\n${item.note}` !== key)].slice(0, MAX);
  emit();
}

export function recentNotes(): readonly RecentNote[] {
  return notes;
}

export function subscribeRecent(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Tests reset the session list between cases. */
export function resetRecentNotes(): void {
  notes = [];
  emit();
}

export function inspectNoteHref(entry: RecentNote): string {
  return `/inspect?${new URLSearchParams({ vault: entry.vault, note: entry.note }).toString()}`;
}
