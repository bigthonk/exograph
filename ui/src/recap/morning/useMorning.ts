// The morning recap's state for the page that shows it: the viewer's access as the server
// last told it, and one reading of what changed since the last recap marked as seen.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { Session } from '../../api/generated';
import { useApi, useReadySession } from '../../app/session-context';
import { quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { readMorning, type Reading } from './read';
import { readSeen, viewerOf } from './seen';

export interface Morning {
  /**
   * The tab's session with the vaults as the server last told them. The page goes by it, so
   * a vault that is taken away leaves the page without a reload.
   */
  session: Session;
  /** The latest reading for this access; undefined until the first one arrives. */
  reading: Reading | undefined;
  /** Why the latest reading failed. */
  error: Error | undefined;
  loading: boolean;
  /** Reads again, from the last recap marked as seen by now. */
  reload: () => void;
  /** Reads again with more pages, when a limit cut the reading short. */
  readFurther: () => void;
  /** Asks the server what the viewer may read now. */
  checkAccess: () => void;
}

const accessOf = (session: Session) => JSON.stringify([viewerOf(session), session.vaults.read]);

/** The viewer's access, asked for again whenever the memory may have changed. */
function useAccess() {
  const tab = useReadySession();
  const api = useApi();
  const [session, setSession] = useState(tab);
  const asked = useRef(0);
  const landed = useRef(0);
  const checkAccess = useCallback(() => {
    const turn = ++asked.current;
    api.session().then(
      (next) => {
        // Another viewer's answer is for a tab that is signing in again.
        if (turn < landed.current || viewerOf(next) !== viewerOf(tab)) return;
        landed.current = turn;
        setSession((now) => (accessOf(now) === accessOf(next) ? now : next));
      },
      // A 401 signs the tab out (session.tsx). Any other failure says nothing about access.
      quietFailure,
    );
  }, [api, tab]);
  useMemoryRefresh(checkAccess);
  return { session, checkAccess };
}

export function useMorning(): Morning {
  const api = useApi();
  const { session, checkAccess } = useAccess();
  const access = accessOf(session);
  const [ask, setAsk] = useState({ turn: 0, further: 1 });
  const request = JSON.stringify([access, ask]);
  const [settled, setSettled] = useState<{ request: string; error?: Error } | null>(null);
  // It stays while another reading runs, and when another fails, but never past the access
  // it was read with.
  const [good, setGood] = useState<{ access: string; reading: Reading } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    readMorning(api, {
      session,
      root: window.location.origin,
      now: Date.now(),
      acknowledged: readSeen(viewerOf(session)),
      further: ask.further,
      signal,
    }).then(
      (reading) => {
        if (signal.aborted) return;
        setGood({ access, reading });
        setSettled({ request });
        if (reading.window.coverage.graph === 'denied') checkAccess();
      },
      (error: unknown) => {
        if (signal.aborted) return;
        setSettled({ request, error: error instanceof Error ? error : new Error(String(error)) });
        // The reader refuses a reading when the access changed under it.
        checkAccess();
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, session, access, ask, request, checkAccess]);

  const reload = () => {
    checkAccess();
    setAsk({ ...ask, turn: ask.turn + 1 });
  };
  const readFurther = () => {
    setAsk({ turn: ask.turn + 1, further: ask.further * 4 });
  };

  const current = settled?.request === request ? settled : null;
  return {
    session,
    reading: good?.access === access ? good.reading : undefined,
    error: current?.error,
    loading: current === null,
    reload,
    readFurther,
    checkAccess,
  };
}
