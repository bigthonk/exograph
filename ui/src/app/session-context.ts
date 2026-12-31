import { createContext, useContext, type RefObject } from 'react';

import type { ApiClient } from '../api/client';
import type { Session } from '../api/generated';
import type { CaptureDraft } from '../compose/capture-request';

// Only a non-sensitive outcome may follow the reviewer to the sign-in screen.
export type ReviewOutcome = 'saved' | 'refused' | 'unknown';
export interface ActiveReview {
  canLeave: () => boolean;
  outcome: ReviewOutcome | null;
}

/** Where the tab stands with the server. */
export type SessionState =
  | { status: 'loading' }
  | {
      status: 'signed-out';
      reason: 'none' | 'rejected';
      review?: ReviewOutcome | undefined;
      hasDraft?: boolean;
    }
  /** No session: no answer came, or the server answered with an error. */
  | { status: 'unreachable'; error: Error }
  | { status: 'ready'; session: Session };

export interface SessionValue {
  state: SessionState;
  api: ApiClient;
  /** Keeps `token` for this tab and asks the server who it names. */
  signIn: (token: string) => void;
  /** An incoming sign-in link may interrupt a review. Sign-out always wins. */
  activeReviewRef?: RefObject<ActiveReview | null>;
  /** Inputs from the open Add form, only while it is mounted. */
  activeCaptureRef?: RefObject<CaptureDraft | null>;
  /** Only an involuntary sign-out can keep an open draft. */
  signOut: (reason?: 'rejected') => void;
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
