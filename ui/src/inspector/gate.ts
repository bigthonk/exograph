// When the inspector offers a write (design spec 1, 8.3, 8.4, 17): only to a person
// writing as themselves (a chain of one), only at Now, and only into a vault the session
// lists under `vaults.write`. The server enforces the same rules; these decide what the
// page offers and the reason it gives.

import type { Session } from '../api/generated';

export type WriteGate =
  | { open: true }
  /** Offered but unavailable: shown `aria-disabled` with this reason. */
  | { open: false; hidden: false; reason: string }
  /** Not offered at all: the caller is not a single person (spec 1). */
  | { open: false; hidden: true };

export const REASON_AS_OF = 'Writes are off while you view a past date. Return to Now to write.';
export const REASON_READ_ONLY = 'You can read this vault and cannot write to it.';
export const REASON_NOT_A_PERSON =
  'Only a person signed in as themselves writes from the inspector.';
export const REASON_NO_VAULT = 'You can read vaults here and cannot write to any of them.';

/** Whether the caller is one person, the only caller the UI writes for. */
export function isSinglePerson(session: Session): boolean {
  const { actor, chain } = session.caller;
  return actor.startsWith('person:') && chain.length <= 1 && (chain[0] ?? actor) === actor;
}

export function writeGate(
  session: Session,
  vault: string | undefined,
  asOf: string | undefined,
): WriteGate {
  if (!isSinglePerson(session)) return { open: false, hidden: true };
  if (asOf) return { open: false, hidden: false, reason: REASON_AS_OF };
  if (vault === undefined || !session.vaults.write.includes(vault)) {
    return { open: false, hidden: false, reason: REASON_READ_ONLY };
  }
  return { open: true };
}
