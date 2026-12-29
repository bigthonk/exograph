import { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';

import type { ApiError } from '../api/client';
import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { countsOf } from '../atlas/code/repositories';
import type { AtlasSnapshot, AtlasStore } from '../atlas/data';

const STARTUP_DELAYS = [250, 750, 2000];

/** Query parameter that reopens the disposable sample walkthrough on any reachable root. */
export const WALKTHROUGH_PARAM = 'walkthrough';
export const WALKTHROUGH_VALUE = '1';

export function isWalkthroughRequested(search: string): boolean {
  return new URLSearchParams(search).get(WALKTHROUGH_PARAM) === WALKTHROUGH_VALUE;
}

/** Address that reopens the walkthrough while preserving the current Atlas selection. */
export function walkthroughHref(search = ''): string {
  const params = new URLSearchParams(search);
  params.set(WALKTHROUGH_PARAM, WALKTHROUGH_VALUE);
  return `/atlas?${params.toString()}`;
}

/** Query string for returning to the current project with the walkthrough flag removed. */
export function exitWalkthroughSearch(search: string): string {
  const params = new URLSearchParams(search);
  params.delete(WALKTHROUGH_PARAM);
  const next = params.toString();
  return next ? `?${next}` : '';
}

/** Whether the address asks for the walkthrough, and the way back to the project under it. */
export function useLeaveWalkthrough(): { requested: boolean; leave: () => void } {
  const location = useLocation();
  const navigate = useNavigate();
  return {
    requested: isWalkthroughRequested(location.search),
    leave: () => {
      void navigate(
        {
          pathname: location.pathname,
          search: exitWalkthroughSearch(location.search),
          hash: location.hash,
        },
        { replace: true },
      );
    },
  };
}

/** Only consider an unfiltered Atlas at Now. A server starting on a new local
 * root may have opened the browser before its indexer created the catalog. */
export function useFirstRun(
  store: AtlasStore,
  snapshot: AtlasSnapshot,
  landing: boolean,
  empty: boolean,
  subordinateError = false,
  pending = false,
) {
  const session = useReadySession();
  const location = useLocation();
  const [dismissed, setDismissed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const { overview, error } = snapshot;
  const reopened = isWalkthroughRequested(location.search);
  const [retry, setRetry] = useState<ApiError | { forOverview: AtlasSnapshot['overview'] }>();
  const requested = retry !== undefined && 'forOverview' in retry;
  const failure = requested ? undefined : retry;
  const hasVaultError = [...snapshot.vaults.values()].some((vault) => vault.status === 'error');
  const [shownReopened, setShownReopened] = useState(false);
  const [leftAtKey, setLeftAtKey] = useState<string | null>(null);
  const enabled =
    !reopened &&
    !dismissed &&
    !shownReopened &&
    location.key !== leftAtKey &&
    landing &&
    snapshot.asOf === null &&
    !snapshot.asOfError;
  // The graph counts only derived notes. Check for sources and repositories
  // before replacing the Atlas. Keep it mounted while the check is pending.
  // Keep a failed check and its RetryLater countdown across filters, Live
  // toggles and walkthrough visits. Allow an explicit retry there without replacing a filtered map.
  const check =
    empty && !overview?.cut && snapshot.asOf === null && (enabled || retry !== undefined);
  // A retained status failure blocks reopening only while that check is still applicable
  // (and therefore visible/retryable in Atlas), or while an explicit status retry is pending.
  const statusBlocked = (check && failure !== undefined) || requested;
  // Reopening waits for a ready overview without overview, vault, selected-note, date or
  // applicable status failures/retries, so server errors and refusals stay visible instead
  // of being masked by sample data.
  const clear =
    reopened &&
    snapshot.status === 'ready' &&
    overview !== null &&
    !snapshot.error &&
    !snapshot.asOfError &&
    !hasVaultError &&
    !subordinateError &&
    !statusBlocked;
  // It also waits for what the Atlas underneath has asked and not yet been told (`pending`),
  // so that a failure among those is never one that takes an open walkthrough away. Once
  // open it stays through later requests, such as the listing of a first note saved
  // elsewhere: only a failure puts the Atlas back in front, and its retry is waited for anew.
  const [opened, setOpened] = useState(false);
  const showReopened = clear && (opened || !pending);
  if (showReopened !== opened) setOpened(showReopened);
  // Leaving an explicitly reopened walkthrough suppresses automatic Welcome only for that
  // returned navigation entry, without permanently dismissing first-run on future visits.
  if (showReopened && !shownReopened) setShownReopened(true);
  if (!reopened && shownReopened) {
    setShownReopened(false);
    setLeftAtKey(location.key);
  }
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
    show: showReopened || (enabled && counts?.noteless === true && counts.repositories === 0),
    /** True when the walkthrough was explicitly reopened via `?walkthrough=1`, not automatic first-run. */
    reopened: showReopened,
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
