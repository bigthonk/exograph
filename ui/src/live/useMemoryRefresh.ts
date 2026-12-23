// A view's side of changes.ts: reads again when the memory changed under the open page.

import { useEffect, useRef } from 'react';

import { subscribeMemoryReadings } from './changes';

/**
 * Calls `refresh` each time the views should read again (changes.ts). `refresh` keeps
 * what the view shows until the new answer arrives. While `hold` is true nothing is
 * read, so a form the person is filling in is left alone; one reading follows when the
 * hold ends, if any was skipped.
 */
export function useMemoryRefresh(refresh: () => void, hold = false) {
  const latest = useRef(refresh);
  useEffect(() => {
    latest.current = refresh;
  });
  const held = useRef(hold);
  const skipped = useRef(false);
  useEffect(() => {
    held.current = hold;
    if (hold || !skipped.current) return;
    skipped.current = false;
    latest.current();
  }, [hold]);
  useEffect(
    () =>
      subscribeMemoryReadings(() => {
        if (held.current) skipped.current = true;
        else latest.current();
      }),
    [],
  );
}
