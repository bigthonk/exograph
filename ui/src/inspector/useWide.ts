// Whether the inspector has room for the note and its lineage side by side: from 1100px
// (design spec 4, 11). Below that, the lineage is a modal drawer.

import { useSyncExternalStore } from 'react';

const QUERY = '(min-width: 1100px)';

function media(): MediaQueryList | undefined {
  return typeof window.matchMedia === 'function' ? window.matchMedia(QUERY) : undefined;
}

function subscribe(onChange: () => void): () => void {
  const list = media();
  list?.addEventListener('change', onChange);
  return () => {
    list?.removeEventListener('change', onChange);
  };
}

/** True from 1100px; true where the width cannot be asked. */
export function useWide(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => media()?.matches ?? true,
    () => true,
  );
}
