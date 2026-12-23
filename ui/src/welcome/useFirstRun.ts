import { useEffect, useState } from 'react';

import { useReadySession } from '../app/session-context';
import type { AtlasSnapshot, AtlasStore } from '../atlas/data';

const STARTUP_DELAYS = [250, 750, 2000];

/** Only consider an unfiltered Atlas at Now. A server starting on a new local
 * root may have opened the browser before its indexer created the catalog. */
export function useFirstRun(store: AtlasStore, snapshot: AtlasSnapshot, landing: boolean) {
  const session = useReadySession();
  const [dismissed, setDismissed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const { overview, error } = snapshot;
  const enabled = landing && !dismissed && snapshot.asOf === null && !snapshot.asOfError;
  const delay = STARTUP_DELAYS[attempt];
  const starting =
    enabled &&
    session.mode === 'local' &&
    !overview &&
    snapshot.status === 'error' &&
    error?.code === 'not_indexed';

  useEffect(() => {
    if (!starting || delay === undefined) return;
    const timer = window.setTimeout(() => {
      setAttempt((n) => n + 1);
      store.retry();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [starting, delay, store]);

  return {
    check: enabled && !error && overview && !overview.cut && snapshot.pendingAsOf === undefined,
    openAtlas: () => {
      setDismissed(true);
      void store.load();
    },
    // Give the local indexer one tick before surfacing a startup error.
    preparing: starting && attempt === 0,
  };
}
