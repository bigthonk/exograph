import { useSyncExternalStore } from 'react';

import { liveAccess, subscribeLiveDiscard } from './bus';

/**
 * The access the live events come under now (bus.ts), for a view that shows something an
 * event said: it renders again in the turn of a discard, and shows only what was heard under
 * the number returned.
 */
export function useLiveAccess(): number {
  return useSyncExternalStore(subscribeLiveDiscard, liveAccess);
}
