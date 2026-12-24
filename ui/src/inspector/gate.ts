// When the inspector offers a write (design spec 1, 8.3, 8.4, 17): only to a person
// writing as themselves (a chain of one), only at Now, only into a vault the session
// lists under `vaults.write`, and never into a source. The server enforces the same rules;
// these decide what the page offers and the reason it gives.

import type { Session } from '../api/generated';
import { isSource } from '../provenance';

export type WriteGate =
  | { open: true }
  /** Offered but unavailable: shown `aria-disabled` with this reason. */
  | { open: false; hidden: false; reason: string }
  /** Not offered at all: the caller is not a single person (spec 1). */
  | { open: false; hidden: true };

export const REASON_AS_OF = 'Writes are off while you view a past date. Return to Now to write.';
export const REASON_READ_ONLY = 'You can read this vault and cannot write to it.';
export const REASON_SOURCE =
  'Sources are read-only here. Write in a note outside sources/ and cite this one there.';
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
  /** The path of the note to write to, once it is known. */
  note?: string,
): WriteGate {
  if (!isSinglePerson(session)) return { open: false, hidden: true };
  const writable = vault !== undefined && session.vaults.write.includes(vault);
  // Before the date: Now does not open a source either.
  if (writable && note !== undefined && isSource(note)) {
    return { open: false, hidden: false, reason: REASON_SOURCE };
  }
  if (asOf) return { open: false, hidden: false, reason: REASON_AS_OF };
  if (!writable) {
    return { open: false, hidden: false, reason: REASON_READ_ONLY };
  }
  return { open: true };
}
