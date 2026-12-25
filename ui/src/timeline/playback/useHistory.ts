// The history asked for, read for this session alone. A newer question cancels an older one.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Session } from '../../api/generated';
import { quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { HistoryReader, type GraphHistory } from '../history';
import type { Ask } from './range';

interface Got {
  /** What it answers: anything else is not shown for it. */
  reader: HistoryReader;
  ask: Ask;
  history?: GraphHistory;
  error?: Error;
  /** Vaults that closed since, for which the history was dropped. */
  closed?: readonly string[];
}

/** What the server last said of the session's vaults. */
interface Seen {
  /** The question on screen when it was asked. */
  ask: Ask;
  /** Vaults of the session that the viewer can no longer read. */
  shut: readonly string[];
}

export interface HistoryState {
  history: GraphHistory | undefined;
  error: Error | undefined;
  loading: boolean;
  /** The viewer lost a vault that the history on screen tells of. */
  closed: readonly string[];
  /** Asks the server what the viewer may still read. */
  recheck: () => void;
}

/** Every vault that a history tells anything of, at the far end of a link too. */
export function vaultsOf({ frames }: GraphHistory): ReadonlySet<string> {
  const found = new Set<string>();
  for (const { nodes, edges, undatedEdges, coverage } of frames) {
    for (const { vault, state } of coverage) if (state !== 'none') found.add(vault);
    for (const { vault } of nodes) found.add(vault);
    for (const { from, to } of [...edges, ...undatedEdges]) {
      found.add(from.vault);
      if (to.vault !== undefined) found.add(to.vault);
    }
  }
  return found;
}

export function useHistory(api: ApiClient, session: Session, ask: Ask): HistoryState {
  const reader = useMemo(() => new HistoryReader(api, session), [api, session]);
  const [got, setGot] = useState<Got | null>(null);
  const [seen, setSeen] = useState<Seen | null>(null);
  useEffect(
    () => () => {
      reader.dispose();
    },
    [reader],
  );
  useEffect(() => {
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
  }, [reader, ask]);

  // The session is asked for with each question, and whenever a vault may have closed. An
  // answer is about the viewer, so it holds for whatever is on screen when it comes. An older
  // one never replaces a newer one, but if it tells of a closed vault the server is asked again.
  const looks = useRef({ sent: 0, landed: 0 });
  const [again, setAgain] = useState(0);
  const look = useCallback(() => {
    const n = (looks.current.sent += 1);
    api.session().then(
      ({ vaults }) => {
        const shut = session.vaults.read.filter((vault) => !vaults.read.includes(vault));
        if (n < looks.current.landed) {
          if (shut.length > 0) setAgain((count) => count + 1);
          return;
        }
        looks.current.landed = n;
        setSeen({ ask, shut });
      },
      (error: unknown) => {
        quietFailure(error);
        // Not known: the next question to the server says so, and a 401 signs the tab out.
        if (n > looks.current.landed) setSeen((was) => ({ ask, shut: was?.shut ?? NONE }));
      },
    );
  }, [api, session, ask]);
  useEffect(look, [look, again]);
  // The memory changed, or the reader was away: what is kept may be out of date too. The days
  // on screen stay as they were read, but not those that tell of a vault that closed.
  const recheck = useCallback(() => {
    reader.forget();
    look();
  }, [reader, look]);
  useMemoryRefresh(recheck);

  // Shown once the server has said what may be read, and dropped for good when that shrinks.
  const mine = got?.reader === reader && got.ask === ask && seen?.ask === ask ? got : null;
  const told = useMemo(() => (mine?.history ? vaultsOf(mine.history) : null), [mine]);
  const gone = told ? (seen?.shut ?? NONE).filter((vault) => told.has(vault)) : NONE;
  if (gone.length > 0) setGot({ reader, ask, closed: gone });
  return {
    history: gone.length > 0 ? undefined : mine?.history,
    error: mine?.error,
    loading: mine === null,
    closed: gone.length > 0 ? gone : (mine?.closed ?? NONE),
    recheck,
  };
}

const NONE: readonly string[] = [];
