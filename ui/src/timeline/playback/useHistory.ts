// The history asked for, read for this session alone. A newer question cancels an older one.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Session } from '../../api/generated';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { HistoryReader, type GraphHistory } from '../history';
import type { Ask } from './range';

interface Got {
  /** What it answers: anything else is not shown for it. */
  reader: HistoryReader;
  ask: Ask;
  history?: GraphHistory;
  error?: Error;
}

export interface HistoryState {
  history: GraphHistory | undefined;
  error: Error | undefined;
  loading: boolean;
  /** The viewer lost a vault of the scope while its history was on screen. */
  closed: readonly string[];
  /** Asks the server what the viewer may still read. */
  recheck: () => void;
}

export function useHistory(api: ApiClient, session: Session, ask: Ask): HistoryState {
  const reader = useMemo(() => new HistoryReader(api, session), [api, session]);
  const [got, setGot] = useState<Got | null>(null);
  const [lost, setLost] = useState<{ ask: Ask; vaults: readonly string[] } | null>(null);
  const closed = lost?.ask === ask ? lost.vaults : NONE;
  useEffect(
    () => () => {
      reader.dispose();
    },
    [reader],
  );
  useEffect(() => {
    if (closed.length > 0) return;
    const controller = new AbortController();
    const { signal } = controller;
    reader.load(ask, { signal }).then(
      (history) => {
        if (!signal.aborted) setGot({ reader, ask, history });
      },
      (error: unknown) => {
        if (signal.aborted) return;
        setGot({ reader, ask, error: error instanceof Error ? error : new Error(String(error)) });
      },
    );
    return () => {
      controller.abort();
    };
  }, [reader, ask, closed]);

  /** Vaults of the session that are known to be lost: said once, and never on screen since. */
  const out = useRef<readonly string[]>(NONE);

  // The memory changed, or the reader was away: what is kept may be out of date, and a vault
  // may have closed. The days on screen stay as they were read, but not those of a vault that
  // the viewer can no longer read.
  const recheck = useCallback(() => {
    reader.forget();
    api.session().then(
      ({ vaults }) => {
        const shut = session.vaults.read.filter((vault) => !vaults.read.includes(vault));
        const gone = ask.scope.vaults.filter((v) => shut.includes(v) && !out.current.includes(v));
        out.current = shut;
        if (gone.length > 0) setLost({ ask, vaults: gone });
      },
      // Not known: the next question to the server says so, and a 401 signs the tab out.
      () => undefined,
    );
  }, [api, session, reader, ask]);
  useMemoryRefresh(recheck);

  const mine = got?.reader === reader && got.ask === ask && closed.length === 0 ? got : null;
  return {
    history: mine?.history,
    error: mine?.error,
    loading: mine === null && closed.length === 0,
    closed,
    recheck,
  };
}

const NONE: readonly string[] = [];
