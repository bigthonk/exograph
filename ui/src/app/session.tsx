import { createRef, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { ApiError, createClient, type ApiClient } from '../api/client';
import { captureTokenFromLocation, clearToken, readToken, storeToken } from '../api/token';
import { canRestore, draftOwner } from '../compose/access';
import { requestCapture, type TriageSaved } from '../compose/capture-request';
import {
  SessionContext,
  type ActiveCapture,
  type ActiveReview,
  type DraftNotice,
  type SessionState,
  type SessionValue,
} from './session-context';

function createTabClient(setState: (state: SessionState) => void, onDropCompose: () => void) {
  const activeReviewRef = createRef<ActiveReview>();
  const activeCaptureRef = createRef<ActiveCapture>();
  const triageSavedRef = createRef<TriageSaved>();
  const activeUrlComposerRef = createRef<boolean>();
  // End the previous sign-in synchronously, even when the next link reuses
  // its token. React may not have unmounted the old shell yet.
  const signInRef = createRef<{ token: string | null; controller: AbortController }>();
  const invalidate = () => {
    signInRef.current?.controller.abort();
    signInRef.current = null;
  };
  const interruptedRef = createRef<ActiveCapture>();
  const draftNotice = (): DraftNotice | undefined => {
    if (!interruptedRef.current) return undefined;
    return interruptedRef.current === 'unavailable' ? 'lost' : 'pending';
  };
  const clearUrlComposer = () => {
    if (activeUrlComposerRef.current || activeCaptureRef.current) onDropCompose();
  };
  // Copy before the sign-in screen unmounts the form. A rejected sign-in
  // or a late refusal from closing the write session must not erase it.
  const keepDraft = () => {
    if (activeCaptureRef.current) interruptedRef.current = activeCaptureRef.current;
  };
  const signOut = (reason?: 'rejected', write?: 'review') => {
    invalidate();
    clearToken();
    clearUrlComposer();
    if (reason === 'rejected') keepDraft();
    else interruptedRef.current = null;
    const active = activeReviewRef.current;
    setState({
      status: 'signed-out',
      reason: reason ?? 'none',
      draft: draftNotice(),
      review: active ? (active.outcome ?? (write === 'review' ? 'refused' : 'unknown')) : undefined,
    });
  };
  const onUnauthorized = (refused: string | null, write?: 'review') => {
    // A call sent with an older token may come back after the tab has a new one
    // (a link opened, a token pasted): that refusal says nothing of the new token.
    if (refused === readToken()) signOut('rejected', write);
  };
  return {
    activeReviewRef,
    activeCaptureRef,
    triageSavedRef,
    activeUrlComposerRef,
    interruptedRef,
    draftNotice,
    signInRef,
    invalidate,
    clearUrlComposer,
    keepDraft,
    signOut,
    tabApi: createClient({ getToken: readToken, onUnauthorized }),
  };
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
  const [dropCompose, setDropCompose] = useState(0);
  const [
    {
      activeReviewRef,
      activeCaptureRef,
      triageSavedRef,
      activeUrlComposerRef,
      interruptedRef,
      draftNotice,
      signInRef,
      invalidate,
      clearUrlComposer,
      keepDraft,
      signOut,
      tabApi,
    },
  ] = useState(() =>
    createTabClient(setState, () => {
      setDropCompose((n) => n + 1);
    }),
  );
  const api = client ?? tabApi;
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!client && !readToken()) return;
    const controller = new AbortController();
    const token = readToken();
    signInRef.current = { token, controller };
    const current = () => !controller.signal.aborted && token === readToken();
    const load = async () => {
      const session = await api.session({ signal: controller.signal });
      const draft = interruptedRef.current;
      // A second restart can overtake the answer to sign-in. Confirm a
      // matching answer before mounting anything that can use the draft.
      if (current() && draft && draft !== 'unavailable' && canRestore(session, draft)) {
        return api.session({ signal: controller.signal });
      }
      return session;
    };
    load().then(
      (session) => {
        // An answer for a token the tab has moved on from is dropped.
        if (!current()) return;
        const draft = interruptedRef.current;
        let draftLost = false;
        if (draft) {
          if (draft === 'unavailable' || !canRestore(session, draft)) {
            draftLost = draft === 'unavailable' || draft.kind === 'triage';
            interruptedRef.current = null;
          }
          // An interrupted draft (whether restored or discarded) supersedes any
          // `?compose=` query parameter left in history.
          setDropCompose((n) => n + 1);
        }
        setState({ status: 'ready', session, draftLost });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.unauthorized) {
          setState({
            status: 'signed-out',
            reason: 'rejected',
            draft: draftNotice(),
          });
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
  }, [api, client, attempt, interruptedRef, signInRef, draftNotice]);

  const retry = useCallback(() => {
    invalidate();
    clearUrlComposer();
    setState({ status: 'loading' });
    setAttempt((n) => n + 1);
  }, [invalidate, clearUrlComposer]);

  // The signed-in shell and its capture listeners have mounted. Only the
  // first successful sign-in can claim the draft, even if access changed.
  useEffect(() => {
    if (state.status !== 'ready') return;
    const draft = interruptedRef.current;
    interruptedRef.current = null;
    const active = signInRef.current;
    if (
      !draft ||
      draft === 'unavailable' ||
      !active?.token ||
      active.controller.signal.aborted ||
      active.token !== readToken() ||
      !canRestore(state.session, draft)
    )
      return;
    const { token, controller } = active;
    const dialogController = new AbortController();
    const bound = api.bindSession?.({
      token,
      signal: AbortSignal.any([controller.signal, dialogController.signal]),
      cleanupSignal: controller.signal,
      accept(fresh) {
        const capture = activeCaptureRef.current;
        const currentVault = capture && capture !== 'unavailable' ? capture.vault : draft.vault;
        if (canRestore(fresh, { ...draft, vault: currentVault })) return true;
        const changedRoot = fresh.rootId && fresh.rootId !== draft.rootId;
        const changedCaller = !fresh.cut && !fresh.caller.cut && draftOwner(fresh) !== draft.owner;
        // A missing marker disables recovery without clearing a valid token.
        if (changedRoot || changedCaller) signOut();
        else {
          if (draft.kind === 'triage') interruptedRef.current = 'unavailable';
          retry();
        }
        return false;
      },
    });
    if (bound) {
      const close = () => {
        dialogController.abort();
      };
      if (draft.kind === 'add') {
        requestCapture({ mode: 'add', recovery: { draft, api: bound, close } });
      } else if (draft.kind === 'correct') {
        requestCapture({
          mode: 'correct',
          ...(draft.line ? { line: draft.line } : {}),
          recovery: { draft, api: bound, close },
        });
      } else {
        requestCapture({ mode: 'composer', recovery: { draft, api: bound, close } });
      }
    }
  }, [state, interruptedRef, signInRef, activeCaptureRef, api, signOut, retry]);

  const signIn = useCallback(
    (token: string) => {
      // A new link in this tab can arrive before the first refusal.
      invalidate();
      clearUrlComposer();
      keepDraft();
      storeToken(token);
      setState({ status: 'loading' });
      setAttempt((n) => n + 1);
    },
    [invalidate, clearUrlComposer, keepDraft],
  );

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

  const value = useMemo<SessionValue>(
    () => ({
      state,
      api,
      signIn,
      signOut,
      retry,
      activeReviewRef,
      activeCaptureRef,
      triageSavedRef,
      activeUrlComposerRef,
      dropCompose,
    }),
    [
      activeReviewRef,
      activeCaptureRef,
      triageSavedRef,
      activeUrlComposerRef,
      dropCompose,
      state,
      api,
      signIn,
      signOut,
      retry,
    ],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
