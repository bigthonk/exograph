// The morning recap's state for the page that shows it: the viewer's access as the server
// last told it, and one reading of what changed since the last recap marked as seen.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { useApi, useReadySession } from '../../app/session-context';
import { quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { reminders, storageKey } from './deferred';
import { accessOf, readMorning, type Reading } from './read';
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
  /**
   * Asks the server what the viewer may read now. True when that is what `session` says;
   * otherwise the access changed, or the server did not answer.
   */
  checkAccess: () => Promise<boolean>;
}

/** The viewer's access, asked for again whenever the memory may have changed. */
function useAccess(onChange: () => void) {
  const tab = useReadySession();
  const api = useApi();
  const [session, setSession] = useState(tab);
  const asked = useRef(0);
  /** The latest question that was answered, and the access it told. */
  const landed = useRef({ turn: 0, access: '' });
  /** The access as the server told it last, or null when it did not answer this time. */
  const ask = useCallback((): Promise<string | null> => {
    const turn = ++asked.current;
    return api.session().then(
      (answer) => {
        // The tab signed in as somebody else than the server now says: nothing here is
        // theirs to see, until the page is loaded again.
        const next =
          viewerOf(answer) === viewerOf(tab) ? answer : { ...tab, vaults: { read: [], write: [] } };
        if (turn > landed.current.turn) {
          landed.current = { turn, access: accessOf(next) };
          setSession((now) => (accessOf(now) === accessOf(next) ? now : next));
        }
        return landed.current.access;
      },
      // A 401 signs the tab out (session.tsx). Any other failure says nothing about access.
      (error: unknown) => {
        quietFailure(error);
        return null;
      },
    );
  }, [api, tab]);
  useMemoryRefresh(() => {
    void ask();
    if (reminders(viewerOf(session)).length) onChange();
  });
  return { session, ask };
}

export function useMorning(): Morning {
  const api = useApi();
  const [ask, setAsk] = useState({ turn: 0, further: 1 });
  const { session, ask: askAccess } = useAccess(() =>
    setAsk((prev) => ({ ...prev, turn: prev.turn + 1 })),
  );
  const access = accessOf(session);
  const request = JSON.stringify([access, ask]);
  const [settled, setSettled] = useState<{ request: string; error?: Error } | null>(null);
  // It stays while another reading runs, and when another fails, but never past the access
  // it was read with.
  const [good, setGood] = useState<{ access: string; reading: Reading } | null>(null);

  // A different tab can defer a question from before this tab's seen cutoff.
  useEffect(() => {
    const key = storageKey(viewerOf(session));
    const changed = (event: StorageEvent) => {
      if (event.key === key || event.key === null)
        setAsk((prev) => ({ ...prev, turn: prev.turn + 1 }));
    };
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [session]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    readMorning(api, {
      session,
      root: window.location.origin,
      now: Date.now(),
      acknowledged: readSeen(viewerOf(session)),
      saved: reminders(viewerOf(session)),
      further: ask.further,
      signal,
    }).then(
      (reading) => {
        if (signal.aborted) return;
        setGood({ access, reading });
        setSettled({ request });
        if (reading.window.coverage.graph === 'denied') void askAccess();
      },
      (error: unknown) => {
        if (signal.aborted) return;
        setSettled({ request, error: error instanceof Error ? error : new Error(String(error)) });
        // The reader refuses a reading when the access changed under it. Then the one before
        // goes as well, whether or not the server answers the next question.
        if (!(error instanceof ApiError || error instanceof RangeError)) setGood(null);
        void askAccess();
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, session, access, ask, request, askAccess]);

  const checkAccess = async () => (await askAccess()) === access;
  const reload = () => {
    void askAccess();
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
