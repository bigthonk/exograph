// Who may write from the UI (design spec 1, 8.3, 8.4): only a person chain of one, and
// only into a vault the session lists as writable. A hosted credential whose chain is
// not a single person may read, and every composer is hidden from it.

import type { SessionInfo } from '../api/client';
import type { Session } from '../api/generated';
import type { CaptureDraft } from './capture-request';

/** The caller is one person acting as themselves. */
export function writesAsPerson(session: Pick<Session, 'caller'>): boolean {
  const { actor, chain } = session.caller;
  return actor.startsWith('person:') && chain.every((identity) => identity === actor);
}

/** The caller may append to `vault` from this page. */
export function canWriteTo(session: Pick<Session, 'caller' | 'vaults'>, vault: string): boolean {
  return writesAsPerson(session) && session.vaults.write.includes(vault);
}

/** Stable across a refresh of the same caller's permissions. */
export function draftOwner({ mode, caller }: Session): string {
  return JSON.stringify([mode, caller.actor, caller.chain, caller.identity_trust, caller.cut]);
}

export function canRestore(
  session: SessionInfo,
  draft: Pick<CaptureDraft, 'rootId' | 'owner' | 'vault'>,
): boolean {
  return (
    !!session.rootId &&
    session.rootId === draft.rootId &&
    draftOwner(session) === draft.owner &&
    destinationVisible(session, draft.vault)
  );
}

export function destinationVisible(session: Session, vault: string): boolean {
  return (
    !session.cut &&
    !session.caller.cut &&
    !session.vaults.cut &&
    session.vaults.read.includes(vault) &&
    canWriteTo(session, vault)
  );
}
