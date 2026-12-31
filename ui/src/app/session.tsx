import { createRef, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { ApiError, createClient, type ApiClient } from '../api/client';
import { captureTokenFromLocation, clearToken, readToken, storeToken } from '../api/token';
import {
  SessionContext,
  type ActiveReview,
  type SessionState,
  type SessionValue,
} from './session-context';

function createTabClient(setState: (state: SessionState) => void) {
  const activeReviewRef = createRef<ActiveReview>();
  const onUnauthorized = (refused: string | null, write?: 'review') => {
    // A call sent with an older token may come back after the tab has a new one
    // (a link opened, a token pasted): that refusal says nothing of the new token.
    if (refused !== readToken()) return;
    clearToken();
    const active = activeReviewRef.current;
    setState({
      status: 'signed-out',
      reason: 'rejected',
      review: active ? (active.outcome ?? (write === 'review' ? 'refused' : 'unknown')) : undefined,
    });
  };
  return { activeReviewRef, tabApi: createClient({ getToken: readToken, onUnauthorized }) };
}

export function SessionProvider({
  children,
  client,
  pendingToken,
}: {
  children: ReactNode;
  /** For tests: a client of their own. */
  client?: ApiClient;
  /** A tab opened from a local inspector can ask it for a token once. */
  pendingToken?: Promise<string | null> | null;
}) {
  const [state, setState] = useState<SessionState>(() =>
    readToken() || client || pendingToken
      ? { status: 'loading' }
      : { status: 'signed-out', reason: 'none' },
  );
  const [{ activeReviewRef, tabApi }] = useState(() => createTabClient(setState));
  const api = client ?? tabApi;
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!client && !readToken()) return;
    const controller = new AbortController();
    api.session({ signal: controller.signal }).then(
      (session) => {
        // An answer for a token the tab has moved on from is dropped.
        if (controller.signal.aborted) return;
        setState({ status: 'ready', session });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.unauthorized) {
          setState({ status: 'signed-out', reason: 'rejected' });
        } else {
          setState({
            status: 'unreachable',
            error: error instanceof Error ? error : new Error(String(error)),
          });
        }
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, client, attempt]);

  const signIn = useCallback((token: string) => {
    storeToken(token);
    setState({ status: 'loading' });
    setAttempt((n) => n + 1);
  }, []);

  // Mount the regular starting screen and hash listener while waiting. An
  // explicit sign-in always wins, even if it arrived before the listener.
  useEffect(() => {
    if (!pendingToken || attempt !== 0) return;
    let active = true;
    void pendingToken.then((offered) => {
      if (!active || readToken()) return;
      const token = captureTokenFromLocation() ?? offered;
      if (token) signIn(token);
      else setState({ status: 'signed-out', reason: 'none' });
    });
    return () => {
      active = false;
    };
  }, [pendingToken, attempt, signIn]);

  // A link with #token= opened in a tab already showing this page changes only the
  // fragment, so the page does not load again: take the token from it here.
  useEffect(() => {
    const onHash = () => {
      const token = captureTokenFromLocation(
        window.location,
        window.history,
        window.sessionStorage,
        activeReviewRef.current?.canLeave ?? null,
      );
      if (token) signIn(token);
    };
    window.addEventListener('hashchange', onHash);
    return () => {
      window.removeEventListener('hashchange', onHash);
    };
  }, [activeReviewRef, signIn]);

  const signOut = useCallback(() => {
    clearToken();
    const active = activeReviewRef.current;
    setState({
      status: 'signed-out',
      reason: 'none',
      review: active ? (active.outcome ?? 'unknown') : undefined,
    });
  }, [activeReviewRef]);
  const retry = useCallback(() => {
    setState({ status: 'loading' });
    setAttempt((n) => n + 1);
  }, []);

  const value = useMemo<SessionValue>(
    () => ({ state, api, signIn, signOut, retry, activeReviewRef }),
    [activeReviewRef, state, api, signIn, signOut, retry],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
