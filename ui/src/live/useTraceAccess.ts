import { useCallback, useLayoutEffect, useRef, useState } from 'react';

import type { Session } from '../api/generated';
import { readToken } from '../api/token';
import { useSession } from '../app/session-context';
import { withholdLiveState } from './state';

/** A cut answer cannot confirm the complete chain and vault lists. */
export function traceScope({ mode, caller, vaults, tools, cut }: Session): string | null {
  if (cut || caller.cut || vaults.cut) return null;
  return JSON.stringify([
    mode,
    caller.actor,
    caller.chain,
    caller.identity_trust,
    vaults.read,
    vaults.write,
    tools,
  ]);
}

type Access = 'ready' | 'checking' | 'hidden' | 'unavailable';

/** The host is keyed by the signed-in scope. Never apply a late check to a later visit. */
export function useTraceAccess(scope: string | null) {
  const { api } = useSession();
  const [token] = useState(() => readToken());
  const [access, setAccess] = useState<Access>(() =>
    document.visibilityState === 'hidden' ? 'hidden' : scope ? 'ready' : 'unavailable',
  );
  const pending = useRef<AbortController | null>(null);

  // A source can deliver a call before React commits the checking state.
  const confirmed = useRef(access === 'ready');
  const mayPublish = useCallback(() => confirmed.current, []);

  useLayoutEffect(() => {
    if (access !== 'checking') withholdLiveState(access !== 'ready');
  }, [access]);

  const hide = useCallback(() => {
    confirmed.current = false;
    pending.current?.abort();
    setAccess('hidden');
  }, []);

  const check = useCallback(() => {
    if (document.visibilityState === 'hidden') {
      hide();
      return;
    }
    pending.current?.abort();
    confirmed.current = false;
    pending.current = new AbortController();
    const { signal } = pending.current;
    // Do not remount a discarded stream until a retry has succeeded.
    setAccess((was) => (was === 'ready' ? 'checking' : was));
    void api
      .session({ signal })
      .then((current) => {
        if (signal.aborted) return;
        confirmed.current =
          scope !== null && token === readToken() && traceScope(current) === scope;
        withholdLiveState(!confirmed.current);
        setAccess(confirmed.current ? 'ready' : 'unavailable');
      })
      .catch(() => {
        if (!signal.aborted) setAccess('unavailable');
      });
    // Before the browser can paint, clear the Atlas filter if the check
    // remains outstanding. A same-turn confirmation need not erase its marks.
    queueMicrotask(() => {
      if (!signal.aborted && !confirmed.current) withholdLiveState(true);
    });
  }, [api, hide, scope, token]);

  useLayoutEffect(() => {
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) check();
    };
    window.addEventListener('focus', check);
    window.addEventListener('pagehide', hide);
    window.addEventListener('pageshow', restore);
    document.addEventListener('visibilitychange', check);
    return () => {
      pending.current?.abort();
      window.removeEventListener('focus', check);
      window.removeEventListener('pagehide', hide);
      window.removeEventListener('pageshow', restore);
      document.removeEventListener('visibilitychange', check);
    };
  }, [check, hide]);

  return { access, check, mayPublish };
}
