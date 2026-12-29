import { createContext, useContext, type RefObject } from 'react';

import type { ApiClient } from '../api/client';
import type { Session } from '../api/generated';

/** Where the tab stands with the server. */
export type SessionState =
  | { status: 'loading' }
  | { status: 'signed-out'; reason: 'none' | 'rejected' }
  /** No session: no answer came, or the server answered with an error. */
  | { status: 'unreachable'; error: Error }
  | { status: 'ready'; session: Session };

export interface SessionValue {
  state: SessionState;
  api: ApiClient;
  /** Keeps `token` for this tab and asks the server who it names. */
  signIn: (token: string) => void;
  /** A pending write may guard voluntary changes. Access revocation always wins. */
  sessionChangeGuardRef?: RefObject<(() => boolean) | null>;
  /** Forgets the tab's token. */
  signOut: () => void;
  /** Asks the server again, after it could not be reached or answered with an error. */
  retry: () => void;
}

export const SessionContext = createContext<SessionValue | null>(null);

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession outside <SessionProvider>');
  return value;
}

/** The typed client of the tab's session. */
export function useApi(): ApiClient {
  return useSession().api;
}

/** The session, inside the signed-in shell, where it is always ready. */
export function useReadySession(): Session {
  const { state } = useSession();
  if (state.status !== 'ready') throw new Error('useReadySession outside the signed-in shell');
  return state.session;
}
