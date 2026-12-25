// The history asked for, read for this session alone. A newer question cancels an older one.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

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
  /** The reader of the session that was asked for. */
  reader: HistoryReader;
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
  /** A call was refused, and the server has not said yet what may be read: show no day. */
  checking: boolean;
  /** For a call that was refused: asks the server what the viewer may still read. */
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
  // one never replaces a newer one, but if it tells of a closed vault it is taken for a refusal.
  const looks = useRef({ sent: 0, landed: 0, needed: 0 });
  const latest = useRef<() => void>(() => undefined);
  const [unknown, setUnknown] = useState<{
    reader: HistoryReader;
    ask: Ask;
    error: Error;
  } | null>(null);
  /** The question whose days are held back since a call was refused. */
  const [held, setHeld] = useState<{ ask: Ask; since: number } | null>(null);
  const look = useCallback(
    (needed: boolean) => {
      const n = (looks.current.sent += 1);
      if (needed) looks.current.needed = n;
      api.session().then(
        ({ vaults }) => {
          const shut = session.vaults.read.filter((vault) => !vaults.read.includes(vault));
          if (n < looks.current.landed) {
            if (shut.length > 0) latest.current();
            return;
          }
          looks.current.landed = n;
          setSeen({ reader, ask, shut });
          setHeld((was) => (was && n < was.since ? was : null));
          setUnknown(null);
        },
        (error: unknown) => {
          // Without an answer nothing new is shown. What already is stays, unless the reason
          // to ask was a refusal. A newer look that is needed too speaks for itself.
          const { landed, needed: last } = looks.current;
          if (!needed || n < last || n < landed) {
            quietFailure(error);
            return;
          }
          looks.current.landed = n;
          setHeld(null);
          setUnknown({
            reader,
            ask,
            error: error instanceof Error ? error : new Error(String(error)),
          });
        },
      );
      return n;
    },
    [api, session, reader, ask],
  );
  useEffect(() => {
    look(true);
  }, [look]);
  const recheck = useCallback(() => {
    reader.forget();
    // Only an answer to this look, or to a later one, brings the days back.
    setHeld({ ask, since: look(true) });
  }, [reader, look, ask]);
  // The one for what is on screen now, also for an answer to an earlier question.
  useLayoutEffect(() => {
    latest.current = recheck;
  }, [recheck]);
  // The memory changed, or the reader was away: what is kept may be out of date too. The days
  // on screen stay as they were read, but not those that tell of a vault that closed.
  const refresh = useCallback(() => {
    reader.forget();
    look(false);
  }, [reader, look]);
  useMemoryRefresh(refresh);

  // Shown once the server has said what may be read, and dropped for good when that shrinks.
  const doubt = unknown?.reader === reader && unknown.ask === ask ? unknown.error : undefined;
  const landed = got?.reader === reader && got.ask === ask ? got : null;
  const cleared = seen?.reader === reader && seen.ask === ask && !doubt;
  const mine = cleared ? landed : null;
  const told = useMemo(() => (mine?.history ? vaultsOf(mine.history) : null), [mine]);
  const gone = told ? (cleared ? seen.shut : NONE).filter((vault) => told.has(vault)) : NONE;
  if (gone.length > 0) setGot({ reader, ask, closed: gone });
  return {
    history: gone.length > 0 ? undefined : mine?.history,
    error: mine?.error ?? doubt,
    loading: mine === null && !doubt,
    closed: gone.length > 0 ? gone : (mine?.closed ?? NONE),
    checking: held?.ask === ask,
    recheck,
  };
}

const NONE: readonly string[] = [];
