// Who may write from the UI (design spec 1, 8.3, 8.4): only a person chain of one, and
// only into a vault the session lists as writable. A hosted credential whose chain is
// not a single person may read, and every composer is hidden from it.

import type { Session } from '../api/generated';

/** The caller is one person acting as themselves. */
export function writesAsPerson(session: Pick<Session, 'caller'>): boolean {
  const { actor, chain } = session.caller;
  return actor.startsWith('person:') && chain.every((identity) => identity === actor);
}

/** The caller may append to `vault` from this page. */
export function canWriteTo(session: Pick<Session, 'caller' | 'vaults'>, vault: string): boolean {
  return writesAsPerson(session) && session.vaults.write.includes(vault);
}
