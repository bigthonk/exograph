import { useEffect, useState } from 'react';

import type { ApiError } from '../api/client';
import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import type { AtlasSnapshot, AtlasStore } from '../atlas/data';

const STARTUP_DELAYS = [250, 750, 2000];

/** Only consider an unfiltered Atlas at Now. A server starting on a new local
 * root may have opened the browser before its indexer created the catalog. */
export function useFirstRun(
  store: AtlasStore,
  snapshot: AtlasSnapshot,
  landing: boolean,
  empty: boolean,
) {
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

  // The graph counts only derived notes. Check for sources and repositories
  // before replacing the Atlas. Keep it mounted while the check is pending.
  const check = enabled && empty && !overview?.cut;
  // Keep the same RetryLater countdown across filters and Live toggles.
  // Only an explicit retry may repeat a refused request.
  const [refusal, setRefusal] = useState<ApiError>();
  const {
    data,
    loading,
    error: statusError,
    reload,
  } = useToolQuery('status', check && !refusal ? {} : null);
  if (statusError?.status === 429 || statusError?.status === 503) setRefusal(statusError);
  useEffect(() => {
    // A disabled query keeps its previous answer. Invalidate it without a
    // request so returning from a deep link waits for fresh counts.
    if (!check) reload();
  }, [check, reload]);

  const preparing = starting && attempt === 0;
  return {
    show:
      !loading &&
      data?.vault.notes === 0 &&
      data.vault.skipped.unreadable === 0 &&
      data.vault.skipped.oversize === 0 &&
      data.totals.repos === 0,
    openAtlas: () => {
      setDismissed(true);
      void store.load();
    },
    preparing,
    loading: preparing || loading,
    check,
    error: refusal ?? statusError,
    reload: () => {
      setRefusal(undefined);
      reload();
    },
  };
}
