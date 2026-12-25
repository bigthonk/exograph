import { useSyncExternalStore } from 'react';

// How often the page came back to the front: access can have changed while it was away.
let returns = 0;
function watch(changed: () => void): () => void {
  const onChange = () => {
    if (document.visibilityState === 'hidden') return;
    returns += 1;
    changed();
  };
  document.addEventListener('visibilitychange', onChange);
  return () => {
    document.removeEventListener('visibilitychange', onChange);
  };
}

/** A number that changes whenever the page comes back to the front. */
export function useReturns(): number {
  return useSyncExternalStore(watch, () => returns);
}
