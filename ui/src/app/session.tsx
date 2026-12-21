import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { ApiError, createClient, type ApiClient } from '../api/client';
import { captureTokenFromLocation, clearToken, readToken, storeToken } from '../api/token';
import { SessionContext, type SessionState, type SessionValue } from './session-context';

export function SessionProvider({
  children,
  client,
}: {
  children: ReactNode;
  /** For tests: a client of their own. */
  client?: ApiClient;
}) {
  const [state, setState] = useState<SessionState>(() =>
    readToken() || client ? { status: 'loading' } : { status: 'signed-out', reason: 'none' },
  );
  const [attempt, setAttempt] = useState(0);

  const api = useMemo(
    () =>
      client ??
      createClient({
        getToken: readToken,
        onUnauthorized: (refused) => {
          // A call sent with an older token may come back after the tab has a new one
          // (a link opened, a token pasted): that refusal says nothing of the new token.
          if (refused !== readToken()) return;
          clearToken();
          setState({ status: 'signed-out', reason: 'rejected' });
        },
      }),
    [client],
  );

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
            message: error instanceof Error ? error.message : String(error),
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
  // A link with #token= opened in a tab already showing this page changes only the
  // fragment, so the page does not load again: take the token from it here.
  useEffect(() => {
    const onHash = () => {
      const token = captureTokenFromLocation();
      if (token) signIn(token);
    };
    window.addEventListener('hashchange', onHash);
    return () => {
      window.removeEventListener('hashchange', onHash);
    };
  }, [signIn]);

  const signOut = useCallback(() => {
    clearToken();
    setState({ status: 'signed-out', reason: 'none' });
  }, []);
  const retry = useCallback(() => {
    setState({ status: 'loading' });
    setAttempt((n) => n + 1);
  }, []);

  const value = useMemo<SessionValue>(
    () => ({ state, api, signIn, signOut, retry }),
    [state, api, signIn, signOut, retry],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
