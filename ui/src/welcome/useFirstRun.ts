import { useEffect, useState } from 'react';

import { useToolQuery } from '../api/hooks';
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
  const enabled = landing && !dismissed && snapshot.asOf === null;
  const delay = STARTUP_DELAYS[attempt];
  const starting =
    enabled && session.mode === 'local' && !overview && error?.code === 'not_indexed';

  useEffect(() => {
    if (!starting || delay === undefined) return;
    const timer = window.setTimeout(() => {
      setAttempt((n) => n + 1);
      store.retry();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [starting, delay, store]);

  // Graph counts derived notes. Only an empty overview needs the second
  // read for source notes, skipped files and configured repositories.
  const check =
    enabled && !error && overview && !overview.cut && overview.vaults.every((v) => v.notes === 0);
  const query = useToolQuery('status', check ? {} : null);
  const status = query.loading ? undefined : query.data;
  return {
    show:
      status?.vault.notes === 0 &&
      status.vault.skipped.unreadable === 0 &&
      status.vault.skipped.oversize === 0 &&
      status.totals.repos === 0,
    openAtlas: () => {
      setDismissed(true);
      void store.load();
    },
    // Give the local indexer one tick before surfacing a startup error.
    preparing: starting && attempt === 0,
    loading: query.loading,
    error: query.error,
    reload: query.reload,
  };
}
