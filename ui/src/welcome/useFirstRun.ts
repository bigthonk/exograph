import { useEffect, useMemo, useState } from 'react';

import type { ApiError } from '../api/client';
import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { countsOf } from '../atlas/code/repositories';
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
  // Keep a failed check and its RetryLater countdown across filters and Live
  // toggles. Allow an explicit retry there without replacing a filtered map.
  const [retry, setRetry] = useState<ApiError | { forOverview: AtlasSnapshot['overview'] }>();
  const check =
    empty && !overview?.cut && snapshot.asOf === null && (enabled || retry !== undefined);
  const requested = retry !== undefined && 'forOverview' in retry;
  const failure = requested ? undefined : retry;
  // A vault listing keeps the same overview, so an explicit retry can finish.
  // A newly accepted overview needs its own counts, even on returning to Now.
  const query = requested || (check && !failure);
  const { data, loading, error: statusError, reload } = useToolQuery('status', query ? {} : null);
  if (requested && retry.forOverview !== overview) {
    setRetry(undefined);
    reload();
  } else if (statusError) setRetry(statusError);
  else if (requested && !loading && data) setRetry(undefined);
  useEffect(() => {
    // A disabled query keeps its previous answer. Invalidate it without a
    // request so returning from a deep link waits for fresh counts.
    if (!query) reload();
  }, [query, reload]);

  // After the first automatic attempt, manual retry remains available
  // between failures, never while the prior request is still in flight.
  const preparing =
    (starting && attempt === 0) ||
    (!overview && snapshot.status === 'loading' && error?.code === 'not_indexed');
  const answer = check && !loading ? data : undefined;
  const counts = useMemo(() => (answer ? countsOf(answer) : undefined), [answer]);
  return {
    show: enabled && counts?.noteless === true && counts.repositories === 0,
    /** What `status` counted, while it is asked here. */
    counts,
    dismissed,
    /** The Atlas has its own words for this memory: the welcome page is not asked for again. */
    dismiss: () => {
      setDismissed(true);
    },
    openAtlas: () => {
      setDismissed(true);
      void store.load();
    },
    preparing,
    loading: preparing || (check && loading),
    /** Nothing is asked of `status` here, or it has answered: no failure, and no retry due. */
    settled: !preparing && (!check || (retry === undefined && !loading && data !== undefined)),
    check,
    error: failure,
    reload: () => {
      setRetry({ forOverview: overview });
      reload();
    },
  };
}
