// What the New note composer (NewNote.tsx) shares with the Inspector page: whether a
// note can be written, and the write handed to the note's view after it.

import type { AppendResult, Session } from '../api/generated';
import { REASON_NO_VAULT, REASON_NOT_A_PERSON, writeGate } from './gate';

/** What the Inspector is handed, in the history entry, after a write from here. */
export interface AppendedState {
  appended: AppendResult;
}

/** The write handed over in a history entry's state, if there is one. */
export function appendedOf(state: unknown): AppendResult | undefined {
  if (typeof state !== 'object' || state === null || !('appended' in state)) return undefined;
  const { appended } = state;
  if (typeof appended !== 'object' || appended === null) return undefined;
  const { vault, note, written } = appended as Partial<AppendResult>;
  return typeof vault === 'string' && typeof note === 'string' && Array.isArray(written)
    ? (appended as AppendResult)
    : undefined;
}

/**
 * Why a new note cannot be written now, or undefined when it can: only a single person,
 * at Now, with a vault to write to (spec 1, 8.1, 8.4).
 */
export function newNoteBlocked(session: Session, asOf: string | undefined): string | undefined {
  // The default vault is the caller's own, listed first (contract 7.3).
  const gate = writeGate(session, session.vaults.write[0], asOf);
  if (gate.open) return undefined;
  if (gate.hidden) return REASON_NOT_A_PERSON;
  return session.vaults.write.length === 0 ? REASON_NO_VAULT : gate.reason;
}
